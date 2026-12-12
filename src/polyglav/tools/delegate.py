from typing import Callable

from ..ui import format_duration



def _elapsed(res) -> str:
    try:
        return format_duration(getattr(res, "duration", 0.0))
    except (TypeError, ValueError):
        return '0s'


def _format_result(res) -> str:
    if res.status == 'error':
        msgs = '; '.join(e.get('message', '') for e in (res.errors or [])
                         if isinstance(e, dict) and e.get('message'))
        return f'Error: delegate failed: {msgs or "unknown error"}'
    if res.status == 'paused':
        return (f'[delegate] paused after {_elapsed(res)} '
                f'(session {res.session}) - resume with '
                f'resume="{res.session}"')
    if res.status == 'cancelled':
        return (f'[delegate] cancelled after {_elapsed(res)} '
                f'(session {res.session})')
    content = (res.content or '').strip()
    if content:
        return f'[delegate] {content}'
    if res.session:
        return f'[delegate] (no content; session {res.session})'
    return '[delegate] (no content)'


def register_delegate_tool(registry, engine) -> Callable:
    @registry.register(
        name='delegate',
        description=(
            "Delegate a self-contained sub-task to an anonymous, role-less "
            "sibling agent and get its result back, to keep this run's context "
            "clean. The sibling inherits this run's mode and permission cap and "
            "cannot exceed the caller. Use it for reading, searching, or "
            "summarizing a self-contained piece of work. For a named specialist "
            "or a team use call."
        ),
        parameters={
            'type': 'object',
            'properties': {
                'task': {
                    'type': 'string',
                    'description': 'A self-contained task for the sibling to '
                                   'complete on its own.',
                },
                'skills': {
                    'type': 'array',
                    'items': {'type': 'string'},
                    'description': 'Skill names to layer over the sibling for '
                                   'this run.',
                },
                'resume': {
                    'type': 'string',
                    'description': 'Resume an existing run or session so the '
                                   'sibling keeps its prior context: a run id '
                                   '(#3), a session id (#ab12cd), a session '
                                   'name, or session:<name>.',
                },
                'context': {
                    'type': 'string',
                    'enum': ['continue', 'compact', 'new'],
                    'description': 'How to treat a resumed context when resume '
                                   'is set: continue (append, default), compact '
                                   '(summarize first), or new (start fresh).',
                },
            },
            'required': ['task'],
        },
        category='delegate',
        permission='delegate',
        key_arg='task',
        short='Delegate a sub-task to an anonymous sibling',
        glyph='↳',
        verb='Delegate',
        loop=True,
    )
    def delegate(task: str, skills: list | None = None, resume: str = '',
                 context: str = 'continue',
                 _config=None, _echo: bool = True) -> str:
        try:
            res = engine.run_subagent('', task, skills=skills, resume=resume,
                                      context=context)
        except ValueError as e:
            return f'Error: {e}'
        if res.status == 'paused':
            engine._pause_after_tool = True
        result = _format_result(res)
        if (_echo and not result.startswith('Error')
                and not getattr(res, 'streamed', False)):
            if engine.ui.output_visible(''):
                engine.ui.sub_result(result, role='')
        return result
    return delegate
