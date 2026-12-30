from pathlib import Path

import yaml


def test_compose():
    app = yaml.safe_load(Path("compose.yaml").read_text())["services"]["app"]
    assert (
        app["ports"] == ["127.0.0.1:18761:8000"]
        and app["healthcheck"]
        and app["mem_limit"]
        and app["logging"]
    )
    docker = Path("Dockerfile").read_text()
    assert "@sha256:" in docker and "USER 10001" in docker
