from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .config import Config


@dataclass
class Workspace:
    id: str = ''
    root: Path = field(default_factory=Path.cwd)
    global_dir: Path | None = None
    plugin_roots: list[Path] = field(default_factory=list)
    token: str = ''

    def __post_init__(self):
        self.id = str(self.id or '')
        self.root = Path(self.root).expanduser().resolve()
        if self.global_dir is not None:
            self.global_dir = Path(self.global_dir).expanduser().resolve()
        self.plugin_roots = [Path(item).expanduser().resolve()
                             for item in (self.plugin_roots or [])]

    @classmethod
    def from_spec(cls, workspace_id: str, spec) -> 'Workspace':
        if isinstance(spec, Workspace):
            if not spec.id:
                spec.id = str(workspace_id or '')
            return spec
        if isinstance(spec, (str, Path)):
            return cls(id=str(workspace_id or ''), root=Path(spec))
        if isinstance(spec, dict):
            root = spec.get('path') or spec.get('root') or Path.cwd()
            return cls(
                id=str(workspace_id or spec.get('id') or ''),
                root=Path(root),
                global_dir=(Path(spec['global_dir'])
                            if spec.get('global_dir') else None),
                plugin_roots=[Path(item) for item in
                              (spec.get('plugin_roots') or [])],
                token=str(spec.get('token') or ''),
            )
        raise ValueError(f'invalid workspace spec for "{workspace_id}"')

    def config(self) -> Config:
        cfg = Config(path=str(self.root),
                     global_dir=(str(self.global_dir)
                                 if self.global_dir is not None else None))
        if self.plugin_roots:
            cfg.apply('plugin_roots',
                      [str(item) for item in self.plugin_roots])
        return cfg

    def describe(self) -> dict:
        return {
            'id': self.id,
            'root': str(self.root),
            'global_dir': str(self.global_dir or Path.home()),
            'plugin_roots': [str(item) for item in self.plugin_roots],
        }

    def to_spec(self) -> dict:
        spec: dict = {'path': str(self.root)}
        if self.global_dir is not None:
            spec['global_dir'] = str(self.global_dir)
        if self.plugin_roots:
            spec['plugin_roots'] = [str(item) for item in self.plugin_roots]
        if self.token:
            spec['token'] = self.token
        return spec
