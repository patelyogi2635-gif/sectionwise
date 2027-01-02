import json

import structlog

from core.logger import bind_request_id, configure_logging


def _last_line(capsys):
    return capsys.readouterr().out.strip().splitlines()[-1]


def test_line_is_json_with_request_id(capsys):
    configure_logging("INFO")
    bind_request_id("abc12345")
    structlog.get_logger().info("step_done", step="retrieve", tokens=12)
    line = json.loads(_last_line(capsys))
    assert line["request_id"] == "abc12345"
    assert line["event"] == "step_done"
    assert line["tokens"] == 12


def test_private_fields_and_secret_values_never_appear(capsys):
    configure_logging("INFO")
    structlog.get_logger().warning(
        "failed at mongodb+srv://user:hunter2@host/db",
        question="hunter2",
        facts={"a": "hunter2"},
        session_token="hunter2",
        mongodb_uri="hunter2",
        api_key="hunter2",
        nested={"details": [{"Authorization": "hunter2", "step": "ok"}]},
        header="Bearer hunter2",
    )
    line = _last_line(capsys)
    assert "hunter2" not in line
    assert json.loads(line)["nested"] == {"details": [{"step": "ok"}]}


def test_level_is_respected(capsys):
    configure_logging("ERROR")
    structlog.get_logger().info("quiet")
    assert capsys.readouterr().out == ""
