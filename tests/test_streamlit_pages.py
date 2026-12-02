"""The Streamlit page (st.py) and its sidebar, run with Streamlit's AppTest; offline."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

from core.utils import config_utils

ROOT = Path(__file__).resolve().parents[1]


def _older_config(monkeypatch, tmp_path, edit):
    """config.yaml.example changed by edit(data), as an older config.yaml would be."""
    config = tmp_path / 'config.yaml'
    data = config_utils.yaml.load((ROOT / 'config.yaml.example').read_text(encoding='utf-8'))
    edit(data)
    with config.open('w', encoding='utf-8') as output:
        config_utils.yaml.dump(data, output)
    monkeypatch.setattr(config_utils, 'CONFIG_PATH', str(config))
    return config


def _saved(config):
    return config_utils.yaml.load(config.read_text(encoding='utf-8'))


def _switch_to_mai(monkeypatch, tmp_path, edit):
    config = _older_config(monkeypatch, tmp_path, edit)
    app = AppTest.from_file(ROOT / 'st.py', default_timeout=60).run()
    runtime = next(item for item in app.selectbox if item.value == 'local')
    app = runtime.set_value('mai').run()
    assert not app.exception
    return config, app


def test_homepage():
    app = AppTest.from_file(ROOT / 'st.py', default_timeout=60).run()
    assert not app.exception


def test_mai_sidebar_adds_credentials_to_an_older_config(monkeypatch, tmp_path):
    def edit(data):
        data['whisper']['runtime'] = 'local'
        data['whisper']['mai_provider'] = 'azure'
        data['whisper'].pop('mai_api_key', None)
        data['whisper'].pop('mai_region', None)

    config, app = _switch_to_mai(monkeypatch, tmp_path, edit)
    speech_key = next(item for item in app.text_input if item.label in ('Azure Speech key', 'Azure Speech 密钥'))
    app = speech_key.set_value('test-key').run()
    assert not app.exception
    saved = _saved(config)['whisper']
    assert saved['runtime'] == 'mai'
    assert saved['mai_api_key'] == 'test-key'


def test_mai_sidebar_switches_to_openrouter_on_older_config(monkeypatch, tmp_path):
    def edit(data):
        data['whisper']['runtime'] = 'local'
        data['whisper'].pop('mai_provider', None)
        data['whisper'].pop('mai_openrouter_api_key', None)

    config, app = _switch_to_mai(monkeypatch, tmp_path, edit)
    provider = next(item for item in app.selectbox if item.label in ('MAI provider', 'MAI 服务商'))
    app = provider.set_value('openrouter').run()
    assert not app.exception
    router_key = next(item for item in app.text_input if item.label in ('OpenRouter API key', 'OpenRouter API 密钥'))
    app = router_key.set_value('test-router-key').run()
    assert not app.exception
    saved = _saved(config)['whisper']
    assert saved['mai_provider'] == 'openrouter'
    assert saved['mai_openrouter_api_key'] == 'test-router-key'
    assert all('Azure Speech region' not in item.label for item in app.text_input)


def test_restoring_the_subtitle_lengths_resets_an_older_config(monkeypatch, tmp_path):
    def edit(data):
        data['max_split_length'] = 25
        data['subtitle']['max_length'] = 75  # the old defaults, made for counted characters
        data['subtitle']['target_multiplier'] = 1.2

    config = _older_config(monkeypatch, tmp_path, edit)

    def page():
        import st as app_page
        app_page._subtitle_length_controls()  # shown once a video is in, before its subtitles are made

    app = AppTest.from_function(page, default_timeout=60).run()
    app = app.button(key='restore_subtitle_length_defaults').click().run()
    assert not app.exception
    saved = _saved(config)
    assert saved['max_split_length'] == 20
    assert saved['subtitle']['max_length'] == 80
    assert saved['subtitle']['target_multiplier'] == 1.0
    assert [box.value for box in app.number_input] == [20, 80]  # and the inputs show them
