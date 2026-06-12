import os
import time

import app.logging_config as logging_config


class _Settings:
    def __init__(self, log_file):
        self.log_file = log_file
        self.log_cleanup_enabled = True
        self.log_retention_days = 7


def test_cleanup_old_logs_removes_old_rotated_files(tmp_path, monkeypatch):
    log_file = tmp_path / "jobhunt.log"
    current = log_file
    old_rotated = tmp_path / "jobhunt.log.1"
    old_other_log = tmp_path / "old.log"
    fresh_rotated = tmp_path / "jobhunt.log.2"
    unrelated = tmp_path / "notes.txt"

    for path in (current, old_rotated, old_other_log, fresh_rotated, unrelated):
        path.write_text("x", encoding="utf-8")

    old_mtime = time.time() - (10 * 24 * 60 * 60)
    fresh_mtime = time.time()
    for path in (old_rotated, old_other_log):
        os.utime(path, (old_mtime, old_mtime))

    os.utime(fresh_rotated, (fresh_mtime, fresh_mtime))
    os.utime(current, (old_mtime, old_mtime))

    monkeypatch.setattr(logging_config, "settings", _Settings(log_file))

    logging_config.cleanup_old_logs()

    assert current.exists()
    assert not old_rotated.exists()
    assert not old_other_log.exists()
    assert fresh_rotated.exists()
    assert unrelated.exists()
