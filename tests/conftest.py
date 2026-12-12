import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from nim.model import build_network, load_config  # noqa: E402
from nim.simulate import simulate  # noqa: E402
from nim.store import build_store  # noqa: E402


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def net(cfg):
    return build_network(cfg)


@pytest.fixture(scope="session")
def sim(cfg, net):
    return simulate(cfg, net=net)


@pytest.fixture(scope="session")
def db(sim):
    return build_store(sim)


@pytest.fixture(scope="session")
def built(tmp_path_factory):
    import subprocess
    out = tmp_path_factory.mktemp("site") / "_site"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "build.py"), "--out", str(out)], check=True)
    return out
