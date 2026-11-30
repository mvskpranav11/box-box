import logging

from logging_setup import RedactingFormatter, log_memory, redact, rss_mb, setup_logging


def test_redact():
    assert redact("key=sk-ant-api03-AbC_d-9 end") == "key=sk-ant-*** end"
    assert redact("nothing here") == "nothing here"


def test_formatter_redacts_args_and_traceback():
    fmt = RedactingFormatter("%(message)s")
    try:
        raise ValueError("bad sk-ant-zzz")
    except ValueError:
        import sys
        rec = logging.LogRecord("t", logging.ERROR, __file__, 1, "got %s", ("sk-ant-abc",), sys.exc_info())
    out = fmt.format(rec)
    assert "sk-ant-abc" not in out and "sk-ant-zzz" not in out
    assert out.startswith("got sk-ant-***")


def test_setup_logging_writes_redacted_file(isolated_home):
    path = setup_logging()
    logging.getLogger("x").info("using sk-ant-topsecret")
    for h in logging.getLogger().handlers:
        h.flush()
    text = path.read_text()
    assert "topsecret" not in text and "sk-ant-***" in text
    logging.getLogger().handlers.clear()


def test_log_memory_debug_only(caplog):
    logger = logging.getLogger("mem")
    caplog.set_level(logging.INFO, logger="mem")
    log_memory(logger, "x")
    assert "RAM" not in caplog.text
    caplog.set_level(logging.DEBUG, logger="mem")
    log_memory(logger, "startup")
    assert "RAM startup:" in caplog.text
    assert rss_mb() > 1


import sys  # noqa: E402

import pytest  # noqa: E402


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGINT) terminates the process on Windows")
def test_sigint_handler_calls_back(qtbot):
    import os
    import signal

    from main import install_sigint_handler

    hits = []
    previous = signal.getsignal(signal.SIGINT)
    try:
        timer = install_sigint_handler(lambda: hits.append(1))
        os.kill(os.getpid(), signal.SIGINT)
        qtbot.waitUntil(lambda: hits == [1], timeout=2000)
        timer.stop()
    finally:
        signal.signal(signal.SIGINT, previous)
