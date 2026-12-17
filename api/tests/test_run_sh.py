"""run.sh is shell, so its generator for the extra domains' sign-in services is run here as a function, in a scratch folder."""

import subprocess
from pathlib import Path

import pytest

RUN_SH = Path(__file__).resolve().parents[2] / "scripts" / "lib" / "domains.sh"  # the file the extra-domain functions live in
SHIM = r"""
die() { echo "$*" >&2; exit 1; }
env_get() { sed -n "s/^$1=//p" .env 2>/dev/null | head -1; }
setenv() { :; }
port_suffix() { [ "$1" = 443 ] && printf '' || printf ':%s' "$1"; }
"""


def render(tmp_path: Path, env: str) -> tuple[str, str]:
    (tmp_path / ".env").write_text(f"DOMAIN=a.dev\nHTTPS_PORT=5902\nEXTRA_DOMAINS=b.org:443,c.net\n{env}")
    pick = f"sed -n '/^normalize_extra_domains/,/^}}/p;/^slug()/p;/^render_domains()/,/^}}/p' {RUN_SH}"
    funcs = subprocess.run(["sh", "-c", pick], check=True, capture_output=True, text=True).stdout
    (tmp_path / "h.sh").write_text(SHIM + funcs)
    subprocess.run(["sh", "-c", ". ./h.sh; render_domains"], cwd=tmp_path, check=True, capture_output=True, text=True)
    return (tmp_path / "docker-compose.domains.yml").read_text(), (tmp_path / ".env").read_text()


@pytest.mark.parametrize("env", ["", "LDAP_LOGIN_PRIMARY_ONLY=true\n", "LDAP_LOGIN_PRIMARY_ONLY=TRUE\n", "LDAP_LOGIN_PRIMARY_ONLY=\n"])
def test_extra_domains_have_no_ldap_login_by_default(tmp_path, env):
    yml, _ = render(tmp_path, env)
    assert "tinyauth-b-org:" in yml and "tinyauth-c-net:" in yml
    assert "TINYAUTH_LDAP" not in yml


@pytest.mark.parametrize("off", ["false", "FALSE", "0", "no", "off"])
def test_switch_off_gives_every_extra_domain_ldap_login(tmp_path, off):
    yml, _ = render(tmp_path, f"LDAP_LOGIN_PRIMARY_ONLY={off}\n")
    assert yml.count("TINYAUTH_LDAP_ADDRESS: ldap://lldap:3890") == 2  # one per extra domain
    assert yml.count("TINYAUTH_LDAP_SEARCHFILTER") == 2
