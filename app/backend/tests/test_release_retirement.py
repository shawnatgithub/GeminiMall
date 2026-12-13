# -*- coding: utf-8 -*-
"""固定发布目录与旧构建脚本已退役 (spec §5 / Task 12)。

这些断言都是"不存在"式的: 退役的判据不是"没人再用它", 而是"再用到就是 bug"。
"""
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]           # app/backend
ROOT = BACKEND.parents[1]                               # 仓库根
SCANNED = [BACKEND / 'app', BACKEND / 'scripts', BACKEND / 'tests',
           BACKEND / 'seed', BACKEND / 'migrations']


def test_config_no_longer_exposes_a_fixed_release_directory():
    from app import config
    assert not hasattr(config, 'RELEASE_SVG_DIR')


def _references_legacy_build(path):
    """True only if this module *imports* the retired script.

    历史出处的文档串/注释里提到 `build_release_svg` 是合法取证（plan Step 1 注释已
    明确要求别为消掉一条注释去改文件）；真正会“再用到就是 bug”的只有 import /
    import_module —— 散文不是引用, 故按 AST 导入目标判定, 不按全文 grep。
    """
    import ast
    tree = ast.parse(path.read_text(encoding='utf-8', errors='replace'), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = ([node.module] if node.module else []) + [a.name for a in node.names]
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
              and node.func.id == 'import_module' and node.args
              and isinstance(node.args[0], ast.Constant)):
            names = [str(node.args[0].value)]
        else:
            continue
        if any('build_release_svg' in str(name) for name in names):
            return True
    return False


def test_legacy_build_script_is_gone_and_nothing_references_it():
    assert not (BACKEND / 'scripts' / 'build_release_svg.py').exists()
    offenders = [str(p.relative_to(BACKEND)) for d in SCANNED for p in d.rglob('*.py')
                 if _references_legacy_build(p)]
    assert offenders == []


@pytest.mark.parametrize('folder, pattern',
                         [('svg/release', '*_release.svg'),
                          ('output/_release', '*_release_report.json')])
def test_shipped_fixed_release_artifacts_are_retired(folder, pattern):
    directory = ROOT / folder
    assert not directory.is_dir() or list(directory.glob(pattern)) == []


def test_deploy_configuration_names_only_the_retired_variable():
    files = list((ROOT / 'deploy').rglob('*')) + [ROOT / 'docker-compose.yml',
                                                  BACKEND / 'docker-entrypoint.sh',
                                                  BACKEND / 'Dockerfile']
    text = '\n'.join(p.read_text(encoding='utf-8', errors='replace') for p in files if p.is_file())
    assert 'CHOUKAI_RELEASE_DIR' not in text
    assert 'RECOVERY_RELEASE_DIR' not in text
