def list_entries(engine) -> str:
    if engine.teams is None:
        return 'Error: teams plugin is not loaded'
    return '\n'.join(_team_line(engine, team) for team in engine.teams.all())


def _team_line(engine, team) -> str:
    if getattr(team, 'type', 'sequential') == 'hierarchical':
        kind = 'hierarchical'
        if team.members:
            chain = f'{team.manager or "(no manager)"} > ' + ' > '.join(
                member.role for member in team.members)
        else:
            chain = f'{team.manager or "(no manager)"} (no members)'
    else:
        kind = 'sequential'
        chain = ' > '.join(stage.role for stage in team.stages) or '(no stages)'
    tags = f' tags={",".join(team.tags)}' if team.tags else ''
    return (f'- {team.name} [{kind}]{tags} ({engine.teams.origin(team.name)}): '
            f'{chain}')


def show(engine, name: str) -> str:
    if engine.teams is None:
        return 'Error: teams plugin is not loaded'
    team = engine.teams.find(name)
    if team is None:
        return f'Error: unknown team "{name}"'
    lines = [f'{team.name} ({engine.teams.origin(name)})',
             f'type: {getattr(team, "type", "sequential")}']
    if team.description:
        lines.append(f'description: {team.description}')
    if team.tags:
        lines.append(f'tags: {", ".join(team.tags)}')
    if getattr(team, 'type', 'sequential') == 'hierarchical':
        lines.append(f'manager: {team.manager or "(none)"}')
        if not team.members:
            lines.append('members: (none)')
        for i, member in enumerate(team.members, 1):
            parts = [f'{i}. {member.role}']
            if member.mode:
                parts.append(f'mode={member.mode}')
            lines.append(' '.join(parts))
            if member.skills:
                lines.append(f'   skills: {", ".join(member.skills)}')
            if member.task_hint:
                lines.append(f'   task_hint: {member.task_hint}')
        return '\n'.join(lines)
    if not team.stages:
        lines.append('stages: (none)')
    for i, stage in enumerate(team.stages, 1):
        parts = [f'{i}. {stage.role}']
        if stage.mode:
            parts.append(f'mode={stage.mode}')
        lines.append(' '.join(parts))
        if stage.skills:
            lines.append(f'   skills: {", ".join(stage.skills)}')
        if stage.task_hint:
            lines.append(f'   task_hint: {stage.task_hint}')
        if stage.handoff_note:
            lines.append(f'   handoff_note: {stage.handoff_note}')
    return '\n'.join(lines)


def save(engine, name: str, values: dict) -> str:
    if engine.teams is None:
        return 'Error: teams plugin is not loaded'
    data = {'name': name, 'type': values.get('type') or 'sequential'}
    for field in ('description', 'tags', 'stages', 'loop', 'manager',
                  'members'):
        if values.get(field) is not None:
            data[field] = values[field]
    engine.teams.put(engine.teams.make(data), scope='local')
    return f'Saved team: {name} (local)'


def remove(engine, name: str) -> str:
    if engine.teams is None:
        return 'Error: teams plugin is not loaded'
    if engine.teams.remove(name):
        return f'Removed team: {name} (local)'
    if engine.teams.find(name) is not None:
        return (f'Error: team "{name}" is not local - override it with save '
                'instead of remove')
    return f'Error: no local team to remove: {name}'


def validate(engine, name: str, values: dict) -> str:
    errors: list[str] = []
    if not name:
        errors.append('name is required')
    shape = str(values.get('type') or 'sequential').strip().lower()
    if shape not in ('sequential', 'hierarchical'):
        errors.append('type must be sequential or hierarchical')
    stages = values.get('stages') or []
    manager = values.get('manager') or ''
    members = values.get('members') or []
    if shape == 'hierarchical':
        if not manager:
            errors.append('a hierarchical team needs a manager')
        elif engine.roles is None or engine.roles.find(manager) is None:
            errors.append(f'manager role "{manager}" is not in the catalog')
        if not members:
            errors.append('a hierarchical team needs at least one member')
        for i, member in enumerate(members, 1):
            role = str((member or {}).get('role') or '')
            if not role:
                errors.append(f'member {i} is missing a role')
            elif engine.roles is None or engine.roles.find(role) is None:
                errors.append(f'member {i} role "{role}" is not in the catalog')
        if stages:
            errors.append('a hierarchical team uses members, not stages')
    else:
        if not stages:
            errors.append('at least one stage is required')
        for i, stage in enumerate(stages, 1):
            role = str((stage or {}).get('role') or '')
            if not role:
                errors.append(f'stage {i} is missing a role')
            elif engine.roles is None or engine.roles.find(role) is None:
                errors.append(f'stage {i} role "{role}" is not in the catalog')
        if manager or members:
            errors.append('a sequential team uses stages, not manager or members')
    if errors:
        return 'Invalid team: ' + '. '.join(errors)
    return f'Team "{name}" is valid.'


def _valid_name(name) -> bool:
    text = str(name or '')
    if not text or text != text.strip():
        return False
    if text in ('.', '..') or text.startswith('.'):
        return False
    return not any(ch in text for ch in ('/', '\\', '\x00'))


def _stage_dict(stage) -> dict:
    return stage.to_body() if hasattr(stage, 'to_body') else dict(stage or {})


def entries(engine) -> list[dict]:
    if engine.teams is None:
        raise ValueError('teams plugin is not loaded')
    out = []
    for team in engine.teams.all():
        out.append({
            'name': team.name,
            'type': getattr(team, 'type', 'sequential'),
            'description': team.description,
            'tags': list(team.tags),
            'manager': getattr(team, 'manager', ''),
            'stages': [_stage_dict(stage) for stage in team.stages],
            'members': [_stage_dict(member) for member in
                        (getattr(team, 'members', []) or [])],
            'origin': engine.teams.origin(team.name),
        })
    return out


def get(engine, name: str) -> dict | None:
    if engine is None or engine.teams is None:
        return None
    team = engine.teams.find(name)
    if team is None:
        return None
    return {
        'name': team.name,
        'type': getattr(team, 'type', 'sequential'),
        'description': team.description,
        'tags': list(team.tags),
        'loop': dict(team.loop or {}),
        'manager': getattr(team, 'manager', ''),
        'stages': [_stage_dict(stage) for stage in team.stages],
        'members': [_stage_dict(member) for member in
                    (getattr(team, 'members', []) or [])],
        'origin': engine.teams.origin(name),
    }


def validate_team(engine, name: str, values: dict | None = None) -> list[str]:
    errors: list[str] = []
    if engine is None or engine.teams is None:
        return ['teams plugin is not loaded']
    values = values if isinstance(values, dict) else {}
    if not name:
        errors.append('name is required')
    elif not _valid_name(name):
        errors.append('invalid team name')
    shape = str(values.get('type') or 'sequential').strip().lower()
    if shape not in ('sequential', 'hierarchical'):
        errors.append('type must be sequential or hierarchical')
    stages = values.get('stages') or []
    manager = values.get('manager') or ''
    members = values.get('members') or []
    if not isinstance(stages, list):
        errors.append('stages must be a list')
        stages = []
    if not isinstance(members, list):
        errors.append('members must be a list')
        members = []
    if shape == 'hierarchical':
        if not manager:
            errors.append('a hierarchical team needs a manager')
        elif engine.roles is None or engine.roles.find(manager) is None:
            errors.append(f'manager role "{manager}" is not in the catalog')
        if not members:
            errors.append('a hierarchical team needs at least one member')
        for i, member in enumerate(members, 1):
            if not isinstance(member, dict):
                errors.append(f'member {i} must be an object')
                continue
            role = str(member.get('role') or '')
            if not role:
                errors.append(f'member {i} is missing a role')
            elif engine.roles is None or engine.roles.find(role) is None:
                errors.append(f'member {i} role "{role}" is not in the catalog')
        if stages:
            errors.append('a hierarchical team uses members, not stages')
    else:
        if not stages:
            errors.append('at least one stage is required')
        for i, stage in enumerate(stages, 1):
            if not isinstance(stage, dict):
                errors.append(f'stage {i} must be an object')
                continue
            role = str(stage.get('role') or '')
            if not role:
                errors.append(f'stage {i} is missing a role')
            elif engine.roles is None or engine.roles.find(role) is None:
                errors.append(f'stage {i} role "{role}" is not in the catalog')
        if manager or members:
            errors.append('a sequential team uses stages, not manager or members')
    return errors


def put_team(engine, name: str, values: dict) -> dict:
    values = dict(values or {})
    errors = validate_team(engine, name, values)
    if errors:
        raise ValueError('; '.join(errors))
    data = {'name': name, 'type': values.get('type') or 'sequential'}
    for field in ('description', 'tags', 'stages', 'loop', 'manager',
                  'members'):
        if values.get(field) is not None:
            data[field] = values[field]
    engine.teams.put(engine.teams.make(data), scope='local')
    return get(engine, name)


def delete_team(engine, name: str) -> bool:
    if engine is None or engine.teams is None:
        raise ValueError('teams plugin is not loaded')
    if engine.teams.remove(name):
        return True
    if engine.teams.find(name) is not None:
        raise ValueError(
            f'team "{name}" is not local - override it with save instead of remove')
    return False
