"""Validate operator-supplied dates; never invent production business milestones."""
import json
import os
from datetime import date
from pathlib import Path


def validate_business_config(value):
    try:
        if not isinstance(value, dict):
            raise ValueError()
        name = value.get('project_name')
        if not isinstance(name, str) or not name.strip():
            raise ValueError()
        def iso_date(raw):
            if not isinstance(raw, str) or date.fromisoformat(raw).isoformat() != raw:
                raise ValueError()
            return raw
        opening = iso_date(value.get('opening_date'))
        milestones = value.get('milestones')
        if not isinstance(milestones, dict) or not milestones:
            raise ValueError()
        if any(not isinstance(key, str) or not key.strip() for key in milestones):
            raise ValueError()
        return {'project_name': name.strip(), 'opening_date': opening,
                'milestones': {key: iso_date(raw) for key, raw in milestones.items()}}
    except (ValueError, TypeError):
        raise ValueError('Business configuration requires a project name, ISO opening date, and named ISO milestone dates') from None


def seed_business_config(required=False):
    path = os.environ.get('BUSINESS_CONFIG_FILE')
    if not path:
        if required:
            raise ValueError('Business configuration file is required in production')
        return {'project_name': '川师南商业项目', 'opening_date': None, 'milestones': {}}
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        raise ValueError('Business configuration file is unreadable or invalid JSON') from None
    return validate_business_config(value)
