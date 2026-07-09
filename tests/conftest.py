import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import schema  # noqa: E402

MINIMAL_STACK = """
stack:
  name: test-stack
  domain: test.example.com
models:
  - id: chat
    preset: qwen/qwen3-4b-instruct
    enabled: true
    gpus: [0]
gateway:
  litellm:
    default_model: chat
"""


def write_stack(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "stack.yaml"
    p.write_text(text, encoding="utf-8")
    return p


@pytest.fixture
def minimal_stack_yaml(tmp_path) -> Path:
    return write_stack(tmp_path, MINIMAL_STACK)


@pytest.fixture(autouse=True, scope="session")
def _restore_real_generated_after_suite():
    """render_all() always writes to the real repo's generated/ dir (it's
    not parameterizable) — tests that render alternate stack.yaml fixtures
    will overwrite it as a side effect. Put it back to match the real
    stack.yaml once the whole test session is done, since generated/ is a
    build artifact operators expect to reflect stack.yaml at rest."""
    yield
    real_stack = REPO_ROOT / "stack.yaml"
    if real_stack.is_file():
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import render  # noqa: E402
        try:
            render.render_all(real_stack)
        except SystemExit:
            pass
