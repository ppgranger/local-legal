from websearch import _is_safe_url


def test_blocks_localhost():
    assert _is_safe_url("http://localhost/") is False
    assert _is_safe_url("http://127.0.0.1/") is False


def test_blocks_private_and_link_local():
    assert _is_safe_url("http://10.0.0.5/") is False
    assert _is_safe_url("http://192.168.1.1/") is False
    # 169.254.169.254 = endpoint de métadonnées cloud (SSRF classique)
    assert _is_safe_url("http://169.254.169.254/") is False


def test_blocks_internal_service_hosts():
    assert _is_safe_url("http://postgres:5432/") is False
    assert _is_safe_url("http://host.docker.internal/") is False


def test_blocks_non_http_schemes():
    assert _is_safe_url("ftp://8.8.8.8/") is False
    assert _is_safe_url("file:///etc/passwd") is False


def test_allows_public_ip():
    assert _is_safe_url("http://8.8.8.8/") is True
    assert _is_safe_url("https://93.184.216.34/") is True
