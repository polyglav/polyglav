import importlib.util
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Config
from .. import get_version


class PluginError(Exception):
    pass


@dataclass
class PluginInfo:
    name: str
    directory: Path
    origin: str = 'local'
    version: str = '0.0.0'
    description: str = ''
    entry: str = 'plugin.py'
    requires: list = field(default_factory=list)
    depends: list = field(default_factory=list)
    provides: dict = field(default_factory=dict)
    source: str = ''
    polyglav_version: str = ''
    python: str = ''
    status: str = 'loaded'
    error: str = ''

    @property
    def global_(self):
        return self.origin == 'global'


DEFAULT_PROVIDES = {'tools': [], 'providers': [], 'commands': [],
                    'config': {}}


@dataclass
class Frontend:
    name: str
    factory: object
    description: str = ''


class FrontendRegistry:
    def __init__(self):
        self._items: dict[str, Frontend] = {}

    def register(self, name: str, factory, description: str = '') -> None:
        key = str(name or '').strip()
        if not key:
            raise ValueError('frontend name is required')
        if key in self._items:
            raise ValueError(f'frontend already registered: {key}')
        self._items[key] = Frontend(key, factory, description)

    def get(self, name: str) -> Frontend | None:
        return self._items.get(str(name or '').strip())

    def names(self) -> list[str]:
        return sorted(self._items)


class CLIRegistry:
    def __init__(self, subparsers, config: Config, plugin_manager=None):
        self.subparsers = subparsers
        self.config = config
        self.plugin_manager = plugin_manager
        self._commands: dict[str, object] = {}

    def add_parser(self, name: str, **kwargs):
        key = str(name or '').strip()
        if not key:
            raise ValueError('command name is required')
        if key in self._commands:
            raise ValueError(f'CLI command already registered: {key}')
        parser = self.subparsers.add_parser(key, **kwargs)
        parser.set_defaults(_polyglav_config=self.config,
                            _polyglav_plugins=self.plugin_manager)
        self._commands[key] = parser
        return parser

    def names(self) -> list[str]:
        return sorted(self._commands)


def version_matches(version: str, constraint: str) -> bool:
    if not constraint:
        return True
    for clause in constraint.split(','):
        clause = clause.strip()
        if not clause:
            continue
        op = None
        for candidate in ('>=', '<=', '==', '>', '<'):
            if clause.startswith(candidate):
                op = candidate
                value = clause[len(candidate):].strip()
                break
        if op is None:
            op = '=='
            value = clause
        cmp = _compare_versions(version, value)
        if op == '>=' and cmp < 0:
            return False
        if op == '<=' and cmp > 0:
            return False
        if op == '>' and cmp <= 0:
            return False
        if op == '<' and cmp >= 0:
            return False
        if op == '==' and cmp != 0:
            return False
    return True


def _version_key(version: str) -> tuple:
    parts = []
    for segment in str(version).split('.'):
        digits = ''
        for ch in segment:
            if ch.isdigit():
                digits += ch
            else:
                break
        parts.append(int(digits) if digits else 0)
    return tuple(parts[:3])


def _compare_versions(a: str, b: str) -> int:
    return (_version_key(a) > _version_key(b)) - (_version_key(a) < _version_key(b))


def _dep_installed(package: str) -> bool:
    try:
        return importlib.util.find_spec(package) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def load_plugin_test_suite(directory: Path):
    import sys as _sys
    import unittest

    suite = unittest.TestSuite()
    tests_dir = Path(directory) / 'tests'
    if not tests_dir.is_dir():
        return suite
    added = False
    if str(directory) not in _sys.path:
        _sys.path.insert(0, str(directory))
        added = True
    try:
        for path in sorted(tests_dir.glob('test*.py')):
            mod_name = f'_polyglav_plugin_tests_{Path(directory).name}_{path.stem}'
            spec = importlib.util.spec_from_file_location(mod_name, str(path))
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            _sys.modules[mod_name] = module
            try:
                spec.loader.exec_module(module)
            except Exception as exc:
                def _failed(path=path, exc=exc):
                    raise AssertionError(
                        f'plugin test module failed to import: {path}: {exc}')
                suite.addTest(unittest.FunctionTestCase(
                    _failed, description=f'import {path.name}'))
                continue
            suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
    finally:
        if added:
            _sys.path.remove(str(directory))
    return suite


class PluginManager:
    def __init__(self, config: Config, global_dir: Path | None = None,
                 extra_roots: list | None = None):
        self.config = config
        self.bundled_dir = self._bundled_dir()
        base = (global_dir if global_dir is not None
                else getattr(config, 'global_dir', None) or Path.home())
        self.global_dir = Path(base) / '.config' / 'polyglav' / 'plugins'
        self.local_dir = config.local_path.parent / 'plugins'
        roots = (extra_roots if extra_roots is not None
                 else (config.get('plugin_roots') or []))
        self.extra_roots = [Path(str(root)).expanduser()
                            for root in (roots or []) if str(root).strip()]
        self._modules: dict[str, object] = {}
        self._plugins: dict[str, PluginInfo] = {}
        self._provider_classes: dict[str, type] = {}
        self._services: dict[str, object] = {}

    @staticmethod
    def _bundled_dir() -> Path:
        try:
            from . import bundled
            return Path(bundled.__path__[0])
        except Exception:
            pass
        candidate = Path(__file__).resolve().parents[3] / 'plugins'
        if candidate.is_dir():
            return candidate
        return Path(__file__).resolve().parent / 'bundled'

    def load(self):
        self._plugins = {}
        self._modules = {}
        self._provider_classes = {}
        self._services = {}
        for base in (self.bundled_dir, self.global_dir,
                     *self.extra_roots, self.local_dir):
            if base.exists():
                self._discover(base)
        cfg = [str(n) for n in (self.config.get('plugins') or [])]
        enabled = set(self._plugins) if not cfg else set(cfg)
        for name, info in self._plugins.items():
            if name not in enabled:
                info.status = 'disabled'
            elif info.status == 'error':
                continue
            elif not self._compatible(info):
                info.status = 'incompatible'
            else:
                info.status = 'pending'
        for name in self._load_order(enabled):
            info = self._plugins[name]
            if info.status != 'pending':
                continue
            blocked = self._blocked_dependency(info, enabled)
            if blocked:
                info.status = 'disabled' if blocked['kind'] == 'disabled' else 'error'
                info.error = blocked['message']
                continue
            self._import(info)
        self._collect_services()
        for info in self._plugins.values():
            if info.status != 'loaded':
                continue
            self.config.register_plugin_defaults(
                info.provides.get('config') or {}, owner=info.name)

    def _load_order(self, enabled: set[str]) -> list[str]:
        order: list[str] = []
        state: dict[str, str] = {}

        def visit(name: str, chain: list[str]) -> None:
            info = self._plugins.get(name)
            if info is None:
                return
            marker = state.get(name)
            if marker == 'done':
                return
            if marker == 'visiting':
                start = chain.index(name) if name in chain else 0
                cycle = chain[start:] + [name]
                message = 'dependency cycle: ' + ' -> '.join(cycle)
                for member in cycle:
                    node = self._plugins.get(member)
                    if node is not None and node.status not in ('loaded', 'error'):
                        node.status = 'error'
                        node.error = message
                return
            state[name] = 'visiting'
            for dep in info.depends:
                visit(str(dep), chain + [name])
            state[name] = 'done'
            order.append(name)

        for name in sorted(enabled):
            visit(name, [])
        return order

    def _blocked_dependency(self, info: PluginInfo, enabled: set[str]) -> dict | None:
        for dep in info.depends:
            dep = str(dep)
            if dep not in self._plugins:
                return {'kind': 'error',
                        'message': f'missing dependency: {dep}'}
            if dep not in enabled:
                return {'kind': 'disabled',
                        'message': f'depends on disabled plugin: {dep}'}
            node = self._plugins[dep]
            if node.status == 'error':
                return {'kind': 'error',
                        'message': f'dependency failed: {dep}'}
            if node.status in ('disabled', 'incompatible'):
                return {'kind': 'disabled',
                        'message': f'dependency unavailable: {dep} ({node.status})'}
        return None

    def _discover(self, base: Path):
        for entry in sorted(base.iterdir()):
            if entry.name == '__init__.py':
                continue
            if entry.is_dir():
                manifest = entry / 'manifest.json'
                if not manifest.exists():
                    continue
                info = self._info_from_manifest(manifest, entry)
            elif entry.suffix == '.py':
                info = self._info_from_file(entry)
            else:
                continue
            self._plugins[info.name] = info

    def _info_from_manifest(self, manifest_path: Path, entry_dir: Path) -> PluginInfo:
        try:
            with open(manifest_path) as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            return self._build_info({'error': f'invalid manifest: {e}'},
                                    entry_dir, entry_dir.name)
        if not isinstance(data, dict):
            return self._build_info({'error': 'invalid manifest: not an object'},
                                    entry_dir, entry_dir.name)
        return self._build_info(data, entry_dir, data.get('name') or entry_dir.name)

    def _info_from_file(self, path: Path) -> PluginInfo:
        side = path.with_suffix('.json')
        data = {}
        if side.exists():
            try:
                with open(side) as f:
                    data = json.load(f)
            except (json.JSONDecodeError, OSError):
                data = {}
            if not isinstance(data, dict):
                data = {}
        data['entry'] = path.name
        return self._build_info(data, path.parent, data.get('name') or path.stem)

    def _build_info(self, data: dict, directory: Path, name: str) -> PluginInfo:
        error = data.pop('error', '') if isinstance(data, dict) else ''
        info = PluginInfo(
            name=name,
            directory=directory,
            origin=self._origin(directory),
            version=str(data.get('version') or '0.0.0'),
            description=str(data.get('description') or ''),
            entry=str(data.get('entry') or 'plugin.py'),
            requires=list(data.get('requires') or []),
            depends=[str(n) for n in (data.get('depends') or [])],
            provides=dict(data.get('provides') or {}),
            source=str(data.get('source') or ''),
            polyglav_version=str(data.get('polyglav_version') or ''),
            python=str(data.get('python') or ''),
        )
        if error:
            info.status = 'error'
            info.error = error
        return info

    def _origin(self, directory: Path) -> str:
        if directory.is_relative_to(self.bundled_dir):
            return 'bundled'
        if directory.is_relative_to(self.global_dir):
            return 'global'
        for root in self.extra_roots:
            try:
                if directory.is_relative_to(root):
                    return 'extra'
            except ValueError:
                continue
        return 'local'

    def _compatible(self, info: PluginInfo) -> bool:
        current = get_version()
        if info.polyglav_version and current != 'unknown':
            if not version_matches(current, info.polyglav_version):
                info.error = f'polyglav {current} does not satisfy {info.polyglav_version}'
                return False
        if info.python:
            py = f'{sys.version_info.major}.{sys.version_info.minor}'
            if not version_matches(py, info.python):
                info.error = f'python {py} does not satisfy {info.python}'
                return False
        return True

    def _import(self, info: PluginInfo):
        entry_path = info.directory / info.entry
        if not entry_path.exists():
            info.status = 'error'
            info.error = f'entry module not found: {info.entry}'
            return
        mod_name = f'_polyglav_plugin_{info.name}'
        try:
            spec = importlib.util.spec_from_file_location(mod_name, str(entry_path))
            if spec is None or spec.loader is None:
                raise ImportError(f'cannot load {entry_path}')
            module = importlib.util.module_from_spec(spec)
            entry_dir = entry_path.parent
            module.__package__ = mod_name
            module.__path__ = [str(entry_dir)]
            sys.modules[mod_name] = module
            added = False
            if str(entry_dir) not in sys.path:
                sys.path.insert(0, str(entry_dir))
                added = True
            try:
                spec.loader.exec_module(module)
            finally:
                if added:
                    sys.path.remove(str(entry_dir))
            info.status = 'loaded'
            self._modules[info.name] = module
            hook = getattr(module, 'register_providers', None)
            if hook:
                providers: dict[str, type] = {}
                hook(providers)
                self._provider_classes.update(providers)
        except Exception as e:
            info.status = 'error'
            info.error = str(e)

    def _collect_services(self):
        for name, module in self._modules.items():
            if self._plugins[name].status != 'loaded':
                continue
            hook = getattr(module, 'register_services', None)
            if not hook:
                continue
            try:
                hook(self._services)
            except Exception as e:
                info = self._plugins[name]
                info.status = 'error'
                info.error = f'register_services failed: {e}'

    def _run_hook(self, hook_name: str, target) -> None:
        for name, module in self._modules.items():
            if self._plugins[name].status != 'loaded':
                continue
            hook = getattr(module, hook_name, None)
            if not hook:
                continue
            try:
                hook(target)
            except Exception as e:
                info = self._plugins[name]
                info.status = 'error'
                info.error = f'{hook_name} failed: {e}'

    def register_tools(self, registry):
        self._run_hook('register_tools', registry)

    def register_commands(self, registry):
        self._run_hook('register_commands', registry)

    def register_roles(self, registry):
        self._run_hook('register_roles', registry)

    def register_teams(self, registry):
        self._run_hook('register_teams', registry)

    def register_skills(self, registry):
        self._run_hook('register_skills', registry)

    def register_catalog(self, registry):
        self._run_hook('register_catalog', registry)

    def register_fixtures(self, fixtures):
        self._run_hook('register_fixtures', fixtures)

    def register_startup(self, hooks: list) -> None:
        self._run_hook('register_startup', hooks)

    def register_cli(self, cli) -> None:
        self._run_hook('register_cli', cli)

    def register_frontends(self, frontends) -> None:
        self._run_hook('register_frontends', frontends)

    def provider_classes(self) -> dict[str, type]:
        return dict(self._provider_classes)

    def service(self, name: str):
        return self._services.get(name)

    def module(self, name: str):
        return self._modules.get(name)

    def status(self) -> list[PluginInfo]:
        return list(self._plugins.values())

    def get(self, name: str) -> PluginInfo | None:
        return self._plugins.get(name)

    def dep_status(self, info: PluginInfo) -> list[tuple[str, bool]]:
        return [(pkg, _dep_installed(pkg)) for pkg in info.requires]

    def install(self, source: str, global_: bool = False,
                deps: bool = False) -> PluginInfo:
        dest_root = self.global_dir if global_ else self.local_dir
        name = self._fetch(source, dest_root)
        self.load()
        info = self._plugins.get(name)
        if info is None:
            raise PluginError(f'installed plugin "{name}" could not be loaded')
        if deps and info.requires:
            for pkg in info.requires:
                self._pip_install(pkg)
        return info

    def update(self, name: str) -> PluginInfo:
        info = self._plugins.get(name)
        if info is None:
            raise PluginError(f'plugin not installed: {name}')
        if info.origin == 'bundled':
            raise PluginError(
                f'{name} is bundled with polyglav - disable it with /plugins disable instead of updating')
        if not info.source:
            raise PluginError(f'plugin {name} has no recorded source to update from')
        if self._is_url(info.source):
            proc = subprocess.run(['git', 'pull'], cwd=str(info.directory),
                                  capture_output=True, text=True)
            if proc.returncode != 0:
                raise PluginError(
                    f'git pull failed: {proc.stderr.strip() or proc.stdout.strip()}')
        else:
            fetched = Path(info.source).expanduser().resolve()
            if not fetched.is_dir():
                raise PluginError(f'update source not found: {info.source}')
            shutil.rmtree(info.directory)
            shutil.copytree(fetched, info.directory)
        self._write_source(info.directory, name, info.source)
        self.load()
        updated = self._plugins.get(name)
        if updated is None:
            raise PluginError(f'plugin {name} could not be reloaded after update')
        return updated

    def uninstall(self, name: str) -> None:
        info = self._plugins.get(name)
        if info is None:
            raise PluginError(f'plugin not installed: {name}')
        if info.origin == 'bundled':
            raise PluginError(
                f'{name} is bundled with polyglav - disable it with /plugins disable instead of uninstalling')
        if info.directory.exists():
            shutil.rmtree(info.directory)
        self.load()

    def install_deps(self, info: PluginInfo) -> None:
        for pkg in info.requires:
            self._pip_install(pkg)

    def _pip_install(self, package: str) -> None:
        proc = subprocess.run([sys.executable, '-m', 'pip', 'install', package],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            raise PluginError(
                f'pip install {package} failed: {proc.stderr.strip()[-400:]}')

    def _fetch(self, source: str, dest_root: Path) -> str:
        dest_root.mkdir(parents=True, exist_ok=True)
        original = source.strip()
        if self._is_url(original):
            tmp = dest_root / '.install_tmp'
            if tmp.exists():
                shutil.rmtree(tmp)
            proc = subprocess.run(['git', 'clone', original, str(tmp)],
                                  capture_output=True, text=True)
            if proc.returncode != 0:
                raise PluginError(
                    f'git clone failed: {proc.stderr.strip() or proc.stdout.strip()}')
            fetched = tmp
            cleanup = True
        else:
            fetched = Path(original).expanduser().resolve()
            if not fetched.is_dir():
                raise PluginError(f'plugin source not found: {original}')
            cleanup = False
        try:
            name = self._plugin_name(fetched)
            dest = dest_root / name
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(fetched, dest)
            self._write_source(dest, name, original)
            return name
        finally:
            if cleanup and tmp.exists():
                shutil.rmtree(tmp)

    def _plugin_name(self, fetched: Path) -> str:
        manifest = fetched / 'manifest.json'
        name = ''
        if manifest.exists():
            try:
                with open(manifest) as f:
                    name = str(json.load(f).get('name') or '')
            except (json.JSONDecodeError, OSError):
                name = ''
        name = name or fetched.name
        cleaned = ''.join(c if c.isalnum() or c in '-_.' else '_'
                          for c in name).strip('.')
        if not cleaned:
            raise PluginError(f'could not determine plugin name from {fetched}')
        return cleaned

    def _write_source(self, directory: Path, name: str, source: str) -> None:
        manifest_path = directory / 'manifest.json'
        data = {'name': name}
        if manifest_path.exists():
            try:
                with open(manifest_path) as f:
                    data.update(json.load(f))
            except (json.JSONDecodeError, OSError):
                pass
        data['source'] = source
        with open(manifest_path, 'w') as f:
            json.dump(data, f, indent=2)

    @staticmethod
    def _is_url(source: str) -> bool:
        return source.startswith(('http://', 'https://', 'git://',
                                  'git@', 'ssh://'))
