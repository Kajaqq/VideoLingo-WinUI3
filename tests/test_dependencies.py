"""Regression checks for the uv environment (pyproject.toml, start.py, env_check.py) and shared audio decoding."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tomllib
import wave

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


env_check = _load('env_check', 'env_check.py')
start = _load('start_script', 'start.py')
PYPROJECT = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
TORCH_PACKAGES = {'torch', 'torchaudio', 'torchvision'}
WHISPERX_PACKAGES = {'whisperx', 'ctranslate2', 'pyannote-audio', 'torchcodec'}

# Marker environments of the supported platforms.
HOSTS = {
    'apple': {'sys_platform': 'darwin', 'platform_system': 'Darwin', 'platform_machine': 'arm64', 'python_version': '3.12'},
    'intel_mac': {'sys_platform': 'darwin', 'platform_system': 'Darwin', 'platform_machine': 'x86_64', 'python_version': '3.12'},
    'linux': {'sys_platform': 'linux', 'platform_system': 'Linux', 'platform_machine': 'x86_64', 'python_version': '3.12'},
    'windows': {'sys_platform': 'win32', 'platform_system': 'Windows', 'platform_machine': 'AMD64', 'python_version': '3.12'},
}


# ------------
# pyproject.toml
# ------------

def _requirements(raw_list, host):
    from packaging.requirements import Requirement
    reqs = {}
    for raw in raw_list:
        req = Requirement(raw)
        if not req.marker or req.marker.evaluate(host):
            reqs.setdefault(req.name.lower(), []).append(req)
    return reqs


def _base(host):
    return _requirements(PYPROJECT['project']['dependencies'], HOSTS[host])


def _extra(name, host):
    return _requirements(PYPROJECT['project']['optional-dependencies'][name], HOSTS[host])


@pytest.mark.parametrize('host,engine,transformers_major', [
    ('apple', 'mlx-audio', '5'),
    ('intel_mac', 'qwen-asr', '4'),
    ('linux', 'qwen-asr', '4'),
    ('windows', 'qwen-asr', '4'),
])
def test_qwen_asr_requirements_follow_platform(monkeypatch, host, engine, transformers_major):
    reqs = _extra('local-asr', host)
    other = {'mlx-audio', 'qwen-asr'} - {engine}
    assert engine in reqs and not other.intersection(reqs)
    assert len(reqs['transformers']) == len(reqs['huggingface-hub']) == 1
    assert reqs['transformers'][0].specifier.contains(transformers_major + '.99')
    assert ('nagisa' in reqs) == (engine == 'mlx-audio')
    monkeypatch.setattr(env_check.platform, 'system', lambda: HOSTS[host]['platform_system'])
    monkeypatch.setattr(env_check.platform, 'machine', lambda: HOSTS[host]['platform_machine'])
    assert env_check.qwen_asr_package() == engine


LOCAL_MODEL_PACKAGES = TORCH_PACKAGES | {
    'qwen-asr', 'mlx-audio', 'transformers', 'huggingface-hub', 'silero-vad', 'librosa', 'demucs',
}


def test_default_dependencies_leave_out_optional_stacks():
    for host in HOSTS:
        names = set(_base(host))
        assert not names.intersection(WHISPERX_PACKAGES)
        assert not names.intersection(LOCAL_MODEL_PACKAGES)
        assert not names.intersection({'moviepy', 'replicate', 'resampy'})
        assert {'spacy', 'openai', 'soundfile'} <= names


@pytest.mark.parametrize('host,torch_from_pypi,demucs', [
    ('apple', True, True), ('intel_mac', True, False), ('linux', False, True), ('windows', False, True),
])
def test_torch_comes_from_cu128_or_cpu_extra_off_macos(host, torch_from_pypi, demucs):
    local_asr = set(_extra('local-asr', host))
    assert bool(TORCH_PACKAGES & local_asr) == torch_from_pypi
    assert not torch_from_pypi or TORCH_PACKAGES <= local_asr
    assert ('demucs' in _extra('demucs', host)) == demucs
    cu128 = _extra('cu128', host)
    cpu = _extra('cpu', host)
    assert set(cu128) == set(cpu) == (set() if torch_from_pypi else TORCH_PACKAGES)
    for name in cu128:
        assert str(cu128[name][0].specifier) == str(cpu[name][0].specifier)


def test_torch_extras_conflict_and_none_is_default():
    uv = PYPROJECT['tool']['uv']
    assert uv['default-groups'] == ['dev']
    assert 'cu128' not in PYPROJECT.get('dependency-groups', {})
    assert [{'extra': 'cpu'}, {'extra': 'cu128'}] in uv['conflicts']
    indexes = {index['name']: index['url'] for index in uv['index']}
    for name in TORCH_PACKAGES:
        sources = {(s.get('extra') or s.get('group')): indexes[s['index']] for s in uv['sources'][name]}
        assert sources == {'cpu': 'https://download.pytorch.org/whl/cpu', 'cu128': 'https://download.pytorch.org/whl/cu128'}


def test_whisperx_extra_skips_macos():
    raw = PYPROJECT['project']['optional-dependencies']['whisperx']
    assert set(_requirements(raw, HOSTS['windows'])) == WHISPERX_PACKAGES
    assert set(_requirements(raw, HOSTS['linux'])) == WHISPERX_PACKAGES
    assert not _requirements(raw, HOSTS['apple']) and not _requirements(raw, HOSTS['intel_mac'])


def test_legacy_install_files_are_gone():
    for name in ('requirements.txt', 'setup.py', 'setup_env.py', 'installer.py', 'install.py', 'launch.py'):
        assert not (ROOT / name).exists(), name


# ------------
# start.py
# ------------

def _venv(tmp_path, **installed):
    venv = tmp_path / 'venv'
    site = start.site_packages(venv)
    site.mkdir(parents=True)
    for name, version in installed.items():
        (site / f'{name}-{version}.dist-info').mkdir()
    return venv


def _args(*argv):
    return start.build_parser().parse_args(list(argv))


API_ONLY = {'whisper': {'runtime': 'mai'}, 'demucs': False}
LOCAL = ['--extra', 'local-asr']


@pytest.mark.parametrize('installed,argv,config,expected', [
    ({}, [], API_ONLY, []),
    ({'torch': '2.8.0+cpu'}, [], API_ONLY, []),
    ({}, [], {}, LOCAL + ['--extra', 'cu128']),
    ({}, [], {'whisper': {'runtime': 'local'}}, LOCAL + ['--extra', 'cu128']),
    ({}, [], {'whisper': {'runtime': 'elevenlabs'}, 'demucs': True}, ['--extra', 'demucs', '--extra', 'cu128']),
    ({}, ['--local-asr'], API_ONLY, LOCAL + ['--extra', 'cu128']),
    ({}, ['--local-asr', '--torch', 'cpu'], API_ONLY, LOCAL + ['--extra', 'cpu']),
    ({}, ['--demucs'], API_ONLY, ['--extra', 'demucs', '--extra', 'cu128']),
    ({'qwen_asr': '0.0.6', 'torch': '2.8.0+cpu'}, [], API_ONLY, LOCAL + ['--extra', 'cpu']),
    ({'mlx_audio': '0.5.5'}, [], API_ONLY, LOCAL + ['--extra', 'cu128']),
    ({'qwen_asr': '0.0.6', 'torch': '2.8.0+cpu'}, ['--torch', 'cu128'], API_ONLY, LOCAL + ['--extra', 'cu128']),
    ({'demucs': '4.1.0', 'torch': '2.8.0+cu128'}, [], API_ONLY, ['--extra', 'demucs', '--extra', 'cu128']),
    ({}, ['--whisperx'], API_ONLY, LOCAL + ['--extra', 'whisperx', '--extra', 'cu128']),
    ({'whisperx': '3.8.6', 'torch': '2.8.0+cpu'}, [], API_ONLY, LOCAL + ['--extra', 'whisperx', '--extra', 'cpu']),
])
def test_sync_options_follow_config_flags_and_installed_extras(tmp_path, installed, argv, config, expected):
    assert start.sync_options(_args(*argv), _venv(tmp_path, **installed), config) == ['--inexact'] + expected


def test_sync_options_read_config_yaml(tmp_path, monkeypatch):
    monkeypatch.setattr(start, 'ROOT', tmp_path)
    venv = _venv(tmp_path)
    assert start.sync_options(_args(), venv) == ['--inexact'] + LOCAL + ['--extra', 'cu128']  # no config: local default
    (tmp_path / 'config.yaml').write_text("whisper:\n  runtime: 'mai'\ndemucs: false\n", encoding='utf-8')
    assert start.sync_options(_args(), venv) == ['--inexact']


def test_environment_dir_follows_uv_project_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(start, 'ROOT', tmp_path)
    monkeypatch.setenv('UV_PROJECT_ENVIRONMENT', 'env')
    assert start.environment_dir() == tmp_path / 'env'
    monkeypatch.setenv('UV_PROJECT_ENVIRONMENT', str(tmp_path / 'abs'))
    assert start.environment_dir() == tmp_path / 'abs'
    monkeypatch.delenv('UV_PROJECT_ENVIRONMENT')
    assert start.environment_dir() == tmp_path / '.venv'


@pytest.mark.parametrize('system,machine,release,expected', [
    ('Darwin', 'x86_64', '13.6', None),
    ('Darwin', 'ppc', '13.6', 'Unsupported macOS CPU architecture'),
    ('Darwin', 'arm64', '13.6.1', 'macOS 14 or newer'),
    ('Darwin', 'arm64', '14.5', None),
    ('Darwin', 'arm64', '26.0', None),
    ('Linux', 'x86_64', '', None),
    ('Windows', 'AMD64', '', None),
])
def test_unsupported_platform(monkeypatch, system, machine, release, expected):
    monkeypatch.setattr(start.platform, 'system', lambda: system)
    monkeypatch.setattr(start.platform, 'machine', lambda: machine)
    monkeypatch.setattr(start.platform, 'mac_ver', lambda: (release, ('', '', ''), ''))
    reason = start.unsupported_platform()
    assert (reason is None) if expected is None else (expected in reason)


def test_old_apple_silicon_mac_can_install_without_local_asr(monkeypatch):
    monkeypatch.setattr(start.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(start.platform, 'machine', lambda: 'arm64')
    monkeypatch.setattr(start.platform, 'mac_ver', lambda: ('13.6.1', ('', '', ''), ''))
    assert start.unsupported_platform(local_asr=False) is None
    assert 'macOS 14' in start.unsupported_platform(local_asr=True)


@pytest.fixture
def start_env(tmp_path, monkeypatch):
    """A fake environment and uv; records every command start.py runs."""
    venv = _venv(tmp_path)
    python = start.python_path(venv)
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text('')
    monkeypatch.setattr(start, 'environment_dir', lambda: venv)
    monkeypatch.setattr(start, 'find_uv', lambda: str(tmp_path / 'uv'))
    monkeypatch.setattr(start, 'unsupported_platform', lambda **kwargs: None)
    monkeypatch.setattr(start, 'load_config', lambda: {})
    calls, codes = [], {}
    def run(cmd, **kwargs):
        calls.append([str(part) for part in cmd])
        key = 'sync' if cmd[1:2] == ['sync'] else cmd[1] if len(cmd) > 1 else ''
        return subprocess.CompletedProcess(cmd, codes.get(key, 0), stdout='', stderr='')
    monkeypatch.setattr(start.subprocess, 'run', run)
    return python, calls, codes


def test_start_syncs_prepares_then_launches(start_env):
    python, calls, _ = start_env
    assert start.main(['--api', '--port', '0']) == 0
    assert calls[0][1:3] == ['sync', '--inexact']
    assert calls[1] == [str(python), 'env_check.py', '--prepare', '--quiet']
    assert calls[2] == [str(python), 'api.py', '--port', '0']
    assert start.main([]) == 0
    assert calls[-1] == [str(python), '-m', 'streamlit', 'run', 'st.py']


def test_failed_sync_does_not_launch(start_env):
    _, calls, codes = start_env
    codes['sync'] = 2
    assert start.main([]) == 2
    assert len(calls) == 1


def test_check_installs_nothing(start_env, capsys):
    python, calls, codes = start_env
    assert start.main(['--check']) == 0
    assert calls[0][1:4] == ['sync', '--check', '--inexact']
    assert calls[1] == [str(python), 'env_check.py', '--check']
    codes['sync'] = 1
    assert start.main(['--check']) == 1
    assert 'does not match uv.lock' in capsys.readouterr().out
    assert all(call[1:3] != ['sync', '--inexact'] for call in calls)


def test_install_creates_config_from_example(start_env, tmp_path, monkeypatch, capsys):
    _, calls, _ = start_env
    monkeypatch.setattr(start, 'ROOT', tmp_path)
    (tmp_path / 'config.yaml.example').write_text('api:\n  key: ""\n', encoding='utf-8')
    assert start.main(['--check']) == 1
    assert 'config.yaml is missing' in capsys.readouterr().out
    assert not (tmp_path / 'config.yaml').exists()
    assert start.main(['--install']) == 0
    assert (tmp_path / 'config.yaml').read_text(encoding='utf-8') == 'api:\n  key: ""\n'
    (tmp_path / 'config.yaml').write_text('kept: 1\n', encoding='utf-8')
    assert start.main(['--install']) == 0
    assert (tmp_path / 'config.yaml').read_text(encoding='utf-8') == 'kept: 1\n'


def test_missing_config_and_example_stops_before_sync(start_env, tmp_path, monkeypatch):
    _, calls, _ = start_env
    monkeypatch.setattr(start, 'ROOT', tmp_path)
    assert start.main(['--install']) == 1
    assert not calls


def test_unsupported_platform_stops_before_sync(start_env, monkeypatch, capsys):
    _, calls, _ = start_env
    monkeypatch.setattr(start, 'unsupported_platform', lambda **kwargs: 'Unsupported macOS CPU architecture')
    assert start.main([]) == 1
    assert not calls
    assert 'ERROR: Unsupported macOS CPU architecture' in capsys.readouterr().out


def test_start_runs_videolingo_python_with_its_own_virtual_env(monkeypatch, tmp_path):
    # `uv run start.py` points VIRTUAL_ENV at uv's script environment; spaCy's model
    # download (`uv pip install`) must install into VideoLingo's environment instead
    monkeypatch.setenv('VIRTUAL_ENV', str(tmp_path / 'uv-script-env'))
    python = tmp_path / '.venv' / 'Scripts' / 'python.exe'
    uv = tmp_path / 'bin' / 'uv.exe'
    env = start.venv_environment(python, str(uv))
    assert env['VIRTUAL_ENV'] == str(tmp_path / '.venv')
    # uv sync warns when VIRTUAL_ENV is not the project environment
    sync_env = start.uv_environment(tmp_path / '.venv')
    assert 'VIRTUAL_ENV' not in sync_env
    assert sync_env['UV_PROJECT_ENVIRONMENT'] == str(tmp_path / '.venv')
    assert env['PATH'].split(start.os.pathsep)[:2] == [str(python.parent), str(uv.parent)]


# ------------
# Docker and Colab
# ------------

def test_docker_syncs_the_lock_and_prepares_ffmpeg():
    dockerfile = (ROOT / 'Dockerfile').read_text(encoding='utf-8')
    assert 'RUN uv sync --locked --inexact' in dockerfile
    assert 'env_check.py --prepare' in dockerfile
    assert 'setup_env' not in dockerfile and 'installer' not in dockerfile


def test_colab_syncs_with_uv():
    cells = json.loads((ROOT / 'VideoLingo_colab.ipynb').read_text(encoding='utf-8'))['cells']
    code = '\n'.join(''.join(cell['source']) for cell in cells if cell['cell_type'] == 'code')
    assert "'uv', 'sync'" in code and "'env_check.py', '--prepare'" in code
    assert 'setup_env' not in code


# ------------
# env_check.py
# ------------

def test_noto_lookup_uses_font_family(monkeypatch):
    monkeypatch.setattr(env_check.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(env_check.shutil, 'which', lambda _: '/usr/bin/fc-match')
    def match(cmd, **kwargs):
        assert cmd == ['fc-match', 'Noto Sans CJK SC']
        return subprocess.CompletedProcess(cmd, 0, stdout='NotoSansCJK-Regular.ttc: "Noto Sans CJK SC"', stderr='')
    monkeypatch.setattr(env_check.subprocess, 'run', match)
    assert env_check.noto_cjk_font_available()


def test_prepare_downloads_ffmpeg_and_reports_failure(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(env_check, 'configure_ffmpeg', lambda **kwargs: calls.append(kwargs))
    monkeypatch.setattr(env_check, 'validate_ffmpeg', lambda: 'FFmpeg test runtime')
    monkeypatch.setattr(env_check, 'install_linux_noto_fonts', lambda: None)
    assert env_check.main(['--prepare', '--quiet']) == 0
    assert calls == [{'download': True, 'required': True}]
    def offline(**kwargs):
        raise RuntimeError('no network')
    monkeypatch.setattr(env_check, 'configure_ffmpeg', offline)
    assert env_check.main(['--prepare']) == 1
    assert 'no network' in capsys.readouterr().out


def test_storage_report_lists_shared_models_without_writing(tmp_path, monkeypatch, capsys):
    pytest.importorskip('huggingface_hub')  # the local-asr extra
    hub = tmp_path / 'hf' / 'hub'
    blob = hub / 'models--Systran--faster-whisper-large-v3' / 'blobs' / 'abc'
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b'x' * 2048)
    snap = hub / 'models--Systran--faster-whisper-large-v3' / 'snapshots' / 'rev'
    snap.mkdir(parents=True)
    (snap / 'model.bin').write_bytes(b'x' * 2048)
    (hub / 'models--Systran--faster-whisper-large-v3' / 'refs').mkdir()
    (hub / 'models--Systran--faster-whisper-large-v3' / 'refs' / 'main').write_text('rev')
    from huggingface_hub import constants
    monkeypatch.setattr(constants, 'HF_HUB_CACHE', str(hub))
    monkeypatch.setenv('HF_HOME', str(tmp_path / 'hf'))
    monkeypatch.setenv('VIDEOLINGO_FFMPEG_DIR', str(tmp_path / 'ffmpeg'))
    before = sorted(p for p in tmp_path.rglob('*'))
    env_check.print_storage_report()
    out = capsys.readouterr().out
    assert f'(HF_HOME): {hub}' in out and 'Systran/faster-whisper-large-v3' in out
    assert '(VIDEOLINGO_FFMPEG_DIR)' in out
    assert sorted(p for p in tmp_path.rglob('*')) == before


def test_storage_report_explains_empty_cache(tmp_path, monkeypatch, capsys):
    pytest.importorskip('huggingface_hub')  # the local-asr extra
    from huggingface_hub import constants
    monkeypatch.setattr(constants, 'HF_HUB_CACHE', str(tmp_path / 'missing'))
    monkeypatch.delenv('VIDEOLINGO_FFMPEG_DIR', raising=False)
    env_check.print_storage_report()
    out = capsys.readouterr().out
    assert 'set HF_HOME' in out and 'managed copy' in out
    assert not (tmp_path / 'missing').exists()


def test_storage_report_recognizes_huggingface_hub_cache(tmp_path, monkeypatch, capsys):
    pytest.importorskip('huggingface_hub')  # the local-asr extra
    from huggingface_hub import constants
    hub = tmp_path / 'legacy-hub'
    monkeypatch.setattr(constants, 'HF_HUB_CACHE', str(hub))
    monkeypatch.delenv('HF_HUB_CACHE', raising=False)
    monkeypatch.delenv('HF_HOME', raising=False)
    monkeypatch.setenv('HUGGINGFACE_HUB_CACHE', str(hub))
    monkeypatch.delenv('VIDEOLINGO_FFMPEG_DIR', raising=False)
    env_check.print_storage_report()
    out = capsys.readouterr().out
    assert f'(HUGGINGFACE_HUB_CACHE): {hub}' in out


def _versions(builds=('cpu', 'cpu', 'cpu'), host='intel_mac'):
    """Installed versions that satisfy the default dependencies and local ASR of a host."""
    versions = {}
    for name, reqs in {**_base(host), **_extra('local-asr', host)}.items():
        lower = [s.version for s in reqs[0].specifier if s.operator in ('==', '>=')]
        versions[name] = lower[0] if lower else '1.0'
    torch_versions = ('2.2.2', '2.2.2', '0.17.2') if host == 'intel_mac' else ('2.8.0', '2.8.0', '0.23.0')
    for name, version, build in zip(('torch', 'torchaudio', 'torchvision'), torch_versions, builds):
        versions[name] = version + ('+' + build if build else '')
    return versions


def _patch_health(monkeypatch, versions, gpu=False, host='intel_mac'):
    # Health checks run as the given host whatever machine runs them, so the Qwen engine
    # and PyTorch versions they expect match the versions above.
    monkeypatch.setattr(env_check, 'package_version', versions.get)
    monkeypatch.setattr(env_check, 'detect_nvidia_gpu', lambda: gpu)
    monkeypatch.setattr(env_check.platform, 'system', lambda: HOSTS[host]['platform_system'])
    monkeypatch.setattr(env_check.platform, 'machine', lambda: HOSTS[host]['platform_machine'])
    monkeypatch.setattr(env_check, 'configure_ffmpeg', lambda **kwargs: Path('/example'))
    monkeypatch.setattr(env_check, 'validate_ffmpeg', lambda: 'FFmpeg test runtime')
    monkeypatch.setattr(env_check, 'noto_cjk_font_available', lambda: True)
    monkeypatch.setattr(env_check, 'whisperx_selected', lambda: False)
    monkeypatch.setattr(env_check, 'local_asr_selected', lambda: True)
    monkeypatch.setattr(env_check, 'demucs_selected', lambda: False)


@pytest.mark.parametrize('builds,expected', [
    (('cu128', 'cu128', 'cu128'), 0),
    (('cpu', 'cpu', 'cpu'), 0),
    (('', '', ''), 0),
    (('cu128', 'cpu', 'cu128'), 1),
])
def test_health_checks_build_family(monkeypatch, builds, expected):
    _patch_health(monkeypatch, _versions(builds))
    assert env_check.health_check(quiet=True) == expected


def test_cpu_build_with_gpu_is_only_a_warning(monkeypatch, capsys):
    _patch_health(monkeypatch, _versions(('cpu', 'cpu', 'cpu'), host='linux'), gpu=True, host='linux')
    assert env_check.health_check() == 0
    assert '--torch cu128' in capsys.readouterr().out


def test_health_check_requires_platform_qwen_package(monkeypatch, capsys):
    versions = _versions(('', '', ''))
    _patch_health(monkeypatch, versions)
    assert env_check.health_check() == 0
    package = env_check.qwen_asr_package()
    del versions[package]
    assert env_check.health_check() == 1
    assert f'missing package: {package}' in capsys.readouterr().out


def test_api_only_install_needs_no_torch_or_local_asr(monkeypatch, capsys):
    versions = {name: value for name, value in _versions(host='windows').items()
                if name not in LOCAL_MODEL_PACKAGES}
    _patch_health(monkeypatch, versions, gpu=True, host='windows')
    monkeypatch.setattr(env_check, 'local_asr_selected', lambda: False)
    assert env_check.health_check() == 0
    assert 'ERROR:' not in capsys.readouterr().out
    monkeypatch.setattr(env_check, 'local_asr_selected', lambda: True)
    assert env_check.health_check() == 1
    output = capsys.readouterr().out
    assert 'missing package: qwen-asr' in output and 'missing package: torch' in output


def test_demucs_selected_but_missing_is_a_warning(monkeypatch, capsys):
    _patch_health(monkeypatch, _versions())
    monkeypatch.setattr(env_check, 'demucs_selected', lambda: True)
    assert env_check.health_check() == 0
    assert 'demucs is not installed' in capsys.readouterr().out


def test_quick_check_detects_missing_dependencies_without_runtime_probes(monkeypatch):
    versions = _versions()
    _patch_health(monkeypatch, versions)
    monkeypatch.setattr(env_check, 'validate_ffmpeg', lambda: pytest.fail('slow FFmpeg probe'))
    monkeypatch.setattr(env_check, 'detect_nvidia_gpu', lambda: pytest.fail('slow GPU probe'))
    monkeypatch.setattr(env_check, 'whisperx_selected', lambda: pytest.fail('slow WhisperX probe'))
    assert env_check.main(['--quick-check', '--quiet']) == 0
    del versions['streamlit']
    assert env_check.main(['--quick-check', '--quiet']) == 1


def test_whisperx_audio_probe_skipped_without_whisperx_backend(monkeypatch):
    _patch_health(monkeypatch, dict(_versions(), whisperx='3.8.6'))
    monkeypatch.setattr(env_check.subprocess, 'run', lambda *a, **k: pytest.fail('TorchCodec is WhisperX-only'))
    assert env_check.health_check(quiet=True) == 0


def test_whisperx_backend_without_package_is_an_error(monkeypatch, capsys):
    _patch_health(monkeypatch, _versions())
    monkeypatch.setattr(env_check, 'whisperx_selected', lambda: True)
    assert env_check.health_check() == 1
    assert 'uv run start.py --whisperx' in capsys.readouterr().out


def test_missing_ffmpeg_is_reported_without_downloading(monkeypatch, capsys):
    _patch_health(monkeypatch, _versions())
    def missing(**kwargs):
        assert kwargs == {'required': True}
        raise RuntimeError('Run uv run start.py')
    monkeypatch.setattr(env_check, 'configure_ffmpeg', missing)
    assert env_check.health_check() == 1
    assert 'Run uv run start.py' in capsys.readouterr().out


@pytest.mark.parametrize('runtime,backend,expected', [('local', 'qwen', False), ('local', 'whisperx', True), ('elevenlabs', 'whisperx', False), ('local', None, False)])
def test_whisperx_probe_follows_selected_backend(tmp_path, monkeypatch, runtime, backend, expected):
    from ruamel.yaml import YAML
    config = {'whisper': {'runtime': runtime}}
    if backend:
        config['whisper']['backend'] = backend
    with (tmp_path / 'config.yaml').open('w') as stream:
        YAML().dump(config, stream)
    monkeypatch.setattr(env_check, 'ROOT', tmp_path)
    assert env_check.whisperx_selected() is expected


@pytest.mark.parametrize('returncode', [0, 1])
def test_whisperx_audio_probe_result(monkeypatch, capsys, returncode):
    _patch_health(monkeypatch, dict(_versions(('', '', '')), whisperx='3.8.6'))
    monkeypatch.setattr(env_check, 'whisperx_selected', lambda: True)
    calls = []
    def probe(cmd, **kwargs):
        calls.append(cmd)
        assert cmd[:2] == [env_check.sys.executable, '-c']
        assert 'check_whisperx_runtime()' in cmd[2]
        assert kwargs['timeout'] == 60
        return subprocess.CompletedProcess(cmd, returncode, stdout='', stderr='missing optional dependency' if returncode else '')
    monkeypatch.setattr(env_check.subprocess, 'run', probe)
    assert env_check.health_check() == returncode
    assert len(calls) == 1
    output = capsys.readouterr().out
    if returncode:
        assert 'WhisperX audio runtime check failed' in output
        assert 'managed FFmpeg installation' in output
        assert 'missing optional dependency' in output
    else:
        assert 'ERROR:' not in output


@pytest.mark.parametrize('error', [
    OSError('synthetic process launch failure'),
    subprocess.TimeoutExpired('torchcodec probe', 60),
])
def test_whisperx_audio_probe_exception_is_an_error(monkeypatch, capsys, error):
    _patch_health(monkeypatch, dict(_versions(), whisperx='3.8.6'))
    monkeypatch.setattr(env_check, 'whisperx_selected', lambda: True)
    def probe(*args, **kwargs):
        raise error
    monkeypatch.setattr(env_check.subprocess, 'run', probe)
    assert env_check.health_check() == 1
    output = capsys.readouterr().out
    assert 'WhisperX audio runtime check failed' in output
    assert str(error) in output


# ------------
# Application behaviour
# ------------

def test_audio_slice(tmp_path):
    from core.asr_backend.audio_preprocess import audio_slice_wav
    path = tmp_path / 'audio.wav'
    subprocess.run(['ffmpeg', '-v','error','-f','lavfi','-i','sine=frequency=440:duration=3','-ar','44100',str(path)], check=True)
    data = audio_slice_wav(path, 1, 2)
    with wave.open(io.BytesIO(data)) as wav:
        assert wav.getframerate() == 16000
        assert wav.getnchannels() == 1
        samples = wav.readframes(32000)
        assert len(samples) == 32000
    with pytest.raises(ValueError):
        audio_slice_wav(path, 2, 1)


def test_homepage():
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file(ROOT / 'st.py', default_timeout=60).run()
    assert not app.exception


def test_mai_sidebar_adds_credentials_to_an_older_config(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    from core.utils import config_utils

    config = tmp_path / 'config.yaml'
    data = config_utils.yaml.load((ROOT / 'config.yaml.example').read_text(encoding='utf-8'))
    data['whisper']['runtime'] = 'local'
    data['whisper']['mai_provider'] = 'azure'
    data['whisper'].pop('mai_api_key', None)
    data['whisper'].pop('mai_region', None)
    with config.open('w', encoding='utf-8') as output:
        config_utils.yaml.dump(data, output)
    monkeypatch.setattr(config_utils, 'CONFIG_PATH', str(config))

    app = AppTest.from_file(ROOT / 'st.py', default_timeout=60).run()
    runtime = next(item for item in app.selectbox if item.value == 'local')
    app = runtime.set_value('mai').run()
    assert not app.exception
    speech_key = next(item for item in app.text_input if item.label in ('Azure Speech key', 'Azure Speech 密钥'))
    app = speech_key.set_value('test-key').run()
    assert not app.exception
    saved = config_utils.yaml.load(config.read_text(encoding='utf-8'))['whisper']
    assert saved['runtime'] == 'mai'
    assert saved['mai_api_key'] == 'test-key'


def test_mai_sidebar_switches_to_openrouter_on_older_config(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    from core.utils import config_utils

    config = tmp_path / 'config.yaml'
    data = config_utils.yaml.load((ROOT / 'config.yaml.example').read_text(encoding='utf-8'))
    data['whisper']['runtime'] = 'local'
    data['whisper'].pop('mai_provider', None)
    data['whisper'].pop('mai_openrouter_api_key', None)
    with config.open('w', encoding='utf-8') as output:
        config_utils.yaml.dump(data, output)
    monkeypatch.setattr(config_utils, 'CONFIG_PATH', str(config))

    app = AppTest.from_file(ROOT / 'st.py', default_timeout=60).run()
    runtime = next(item for item in app.selectbox if item.value == 'local')
    app = runtime.set_value('mai').run()
    assert not app.exception
    provider = next(item for item in app.selectbox if item.label in ('MAI provider', 'MAI 服务商'))
    app = provider.set_value('openrouter').run()
    assert not app.exception
    router_key = next(item for item in app.text_input if item.label in ('OpenRouter API key', 'OpenRouter API 密钥'))
    app = router_key.set_value('test-router-key').run()
    assert not app.exception
    saved = config_utils.yaml.load(config.read_text(encoding='utf-8'))['whisper']
    assert saved['mai_provider'] == 'openrouter'
    assert saved['mai_openrouter_api_key'] == 'test-router-key'
    assert all('Azure Speech region' not in item.label for item in app.text_input)



def test_restoring_the_subtitle_lengths_resets_an_older_config(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    from core.utils import config_utils

    config = tmp_path / 'config.yaml'
    data = config_utils.yaml.load((ROOT / 'config.yaml.example').read_text(encoding='utf-8'))
    data['max_split_length'] = 25
    data['subtitle']['max_length'] = 75  # the old defaults, made for counted characters
    data['subtitle']['target_multiplier'] = 1.2
    with config.open('w', encoding='utf-8') as output:
        config_utils.yaml.dump(data, output)
    monkeypatch.setattr(config_utils, 'CONFIG_PATH', str(config))

    def page():
        import st as app_page
        app_page._subtitle_length_controls()  # shown once a video is in, before its subtitles are made

    app = AppTest.from_function(page, default_timeout=60).run()
    app = app.button(key='restore_subtitle_length_defaults').click().run()
    assert not app.exception
    saved = config_utils.yaml.load(config.read_text(encoding='utf-8'))
    assert saved['max_split_length'] == 20
    assert saved['subtitle']['max_length'] == 80
    assert saved['subtitle']['target_multiplier'] == 1.0
    assert [box.value for box in app.number_input] == [20, 80]  # and the inputs show them

def test_fractional_tts_durations(monkeypatch):
    import pandas as pd
    from core import _10_gen_audio as audio
    monkeypatch.setattr(audio, 'process_row', lambda row, tasks: (row['number'], 4.08))
    monkeypatch.setattr(audio, 'load_key', lambda key: 'edge_tts' if key == 'tts_method' else 2)
    tasks = pd.DataFrame({'number': range(7)})
    result = audio.generate_tts_audio(tasks)
    assert result['real_dur'].tolist() == [4.08] * 7


def test_edge_tts_uses_current_interpreter(monkeypatch, tmp_path):
    import sys
    from core.tts_backend import edge_tts as backend
    monkeypatch.setattr(backend, 'load_key', lambda key: {'voice':'en-US-JennyNeural'})
    calls = []
    monkeypatch.setattr(backend.subprocess, 'run', lambda cmd, **kwargs: calls.append(cmd))
    backend.edge_tts('hello', tmp_path / 'speech.mp3')
    assert calls[0][:3] == [sys.executable, '-m', 'edge_tts']


def test_numpy_timestamps_roundtrip(monkeypatch, tmp_path):
    import ast
    import numpy as np
    import pandas as pd
    from core import _10_gen_audio as audio
    monkeypatch.setattr(audio, 'load_key', lambda key: 1.2 if key.endswith('accept') else 1.0)
    monkeypatch.setattr(audio, 'adjust_audio_speed', lambda *args: None)
    monkeypatch.setattr(audio, 'get_audio_duration', lambda path: 0.5)
    tasks = pd.DataFrame({'number':[1,2], 'cut_off':[0,1], 'real_dur':[0.5,0.5], 'tol_dur':[1.0,1.0], 'tolerance':[0.0,0.0], 'gap':[np.float64(0.1),0.0], 'start_time':['00:00:00.000','00:00:01.000'], 'end_time':['00:00:01.000','00:00:02.000'], 'lines':[['hello'],['world']]})
    result = audio.merge_chunks(tasks)
    path = tmp_path / 'tasks.xlsx'
    result.to_excel(path, index=False)
    restored = pd.read_excel(path)
    for value in restored['new_sub_times']:
        assert isinstance(ast.literal_eval(value)[0][0], float)


@pytest.mark.skipif(not __import__('os').environ.get('VIDEOLINGO_TEST_SERVER'), reason='Opt-in live server check')
def test_live_server(tmp_path):
    import socket
    import sys
    import time
    import requests
    from websockets.sync.client import connect
    from streamlit.proto.BackMsg_pb2 import BackMsg
    from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with (tmp_path / 'server.log').open('w', encoding='utf-8') as log:
        proc = subprocess.Popen([sys.executable,'-m','streamlit','run',str(ROOT / 'st.py'),'--server.address=127.0.0.1',f'--server.port={port}','--server.headless=true','--browser.gatherUsageStats=false'],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        try:
            session = requests.Session()
            session.trust_env = False
            deadline = time.monotonic() + 45
            while True:
                assert proc.poll() is None
                try:
                    if session.get(f'http://127.0.0.1:{port}/_stcore/health',timeout=2).ok:
                        break
                except requests.RequestException:
                    pass
                assert time.monotonic() < deadline
                time.sleep(0.2)
            with connect(f'ws://127.0.0.1:{port}/_stcore/stream',origin=f'http://127.0.0.1:{port}',subprotocols=['streamlit'],proxy=None,max_size=10_000_000) as ws:
                request = BackMsg()
                request.rerun_script.query_string = ''
                ws.send(request.SerializeToString())
                saw_delta = False
                while True:
                    msg = ForwardMsg.FromString(ws.recv(timeout=60))
                    if msg.WhichOneof('type') == 'delta':
                        saw_delta = True
                        assert not msg.delta.new_element.HasField('exception')
                    if msg.WhichOneof('type') == 'script_finished':
                        assert saw_delta and msg.script_finished == ForwardMsg.FINISHED_SUCCESSFULLY
                        break
        finally:
            proc.terminate()
            proc.wait(timeout=20)

@pytest.mark.parametrize('system,machine,gpu,memory,bf16,precision,note', [
    ('Windows', 'AMD64', True, 8151, True, 'BF16', None),
    ('Windows', 'AMD64', True, 6144, False, 'FP16', 'limited GPU memory'),
    ('Linux', 'x86_64', True, 16384, True, 'BF16', None),
    ('Linux', 'x86_64', False, 0, False, 'FP32', 'CPU recognition is slow'),
    ('Darwin', 'arm64', False, 0, False, '8-bit', None),
])
def test_asr_install_summary_matches_device(monkeypatch, tmp_path, capsys,
                                           system, machine, gpu, memory, bf16, precision, note):
    import sys
    from types import SimpleNamespace
    config = tmp_path / 'config.yaml'
    config.write_text('display_language: en\nwhisper:\n  qwen_model: 0.6b\n', encoding='utf-8')
    before = config.read_bytes()
    monkeypatch.setattr(env_check, 'ROOT', tmp_path)
    monkeypatch.setattr(env_check.platform, 'system', lambda: system)
    monkeypatch.setattr(env_check.platform, 'machine', lambda: machine)
    cuda = SimpleNamespace(is_available=lambda: gpu, is_bf16_supported=lambda: bf16,
                           get_device_properties=lambda _: SimpleNamespace(name='Test GPU', total_memory=memory * 1024**2))
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(cuda=cuda))
    env_check.print_asr_summary()
    output = capsys.readouterr().out
    assert f'Model: Qwen3-ASR-0.6B ({precision})' in output
    assert 'Aligner: Qwen3-ForcedAligner-0.6B' in output
    assert ('limited GPU memory' in output) == (note == 'limited GPU memory')
    assert ('CPU recognition is slow' in output) == (note == 'CPU recognition is slow')
    assert config.read_bytes() == before


def test_asr_install_summary_probe_failure_is_nonfatal(monkeypatch, tmp_path, capsys):
    import sys
    from types import SimpleNamespace
    (tmp_path / 'config.yaml').write_text('invalid: [', encoding='utf-8')
    monkeypatch.setattr(env_check, 'ROOT', tmp_path)
    monkeypatch.setattr(env_check, 'apple_silicon', lambda: False)
    def unavailable():
        raise RuntimeError('driver unavailable')
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(cuda=SimpleNamespace(is_available=unavailable)))
    env_check.print_asr_summary()
    output = capsys.readouterr().out
    assert 'Device information unavailable' in output
    assert 'Qwen3-ASR-1.7B' in output
