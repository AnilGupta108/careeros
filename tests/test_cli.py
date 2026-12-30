import socket

from careeros.__main__ import port_busy_message, port_free


def test_busy_port_is_detected_with_clear_message():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        assert port_free("127.0.0.1", port) is False
        msg = port_busy_message("127.0.0.1", port)
    assert f"Port {port}" in msg and "CAREEROS_PORT" in msg
    assert port_free("127.0.0.1", port) is True
