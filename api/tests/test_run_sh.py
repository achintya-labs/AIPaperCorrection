"""run.sh is shell, so its domain handling (scripts/lib/domains.sh) and .env migration (scripts/lib/env.sh) are run here as functions, in a
scratch folder."""

import subprocess
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[2] / "scripts" / "lib"
SHIM = r"""
die() { echo "$*" >&2; exit 1; }
cfg_step() { :; }; info() { echo "INFO $*"; }; warn() { echo "WARN $*"; }
"""
BASE = "PRIMARY_DOMAIN=a.dev\nGATEWAY_PORT=5902\n"


def sh(tmp_path: Path, env: str, script: str, check: bool = True) -> subprocess.CompletedProcess:
    (tmp_path / ".env").write_text(env)
    (tmp_path / "h.sh").write_text(SHIM + (LIB / "env.sh").read_text() + (LIB / "domains.sh").read_text())
    return subprocess.run(["sh", "-c", f". ./h.sh; {script}"], cwd=tmp_path, check=check, capture_output=True, text=True)


def render(tmp_path: Path, env: str) -> tuple[str, str]:
    sh(tmp_path, BASE + "ADDITIONAL_DOMAINS=b.org:443,c.net\n" + env, "render_domains")
    return (tmp_path / "docker-compose.domains.yml").read_text(), (tmp_path / "gateway/sites/domains.caddy").read_text()


@pytest.mark.parametrize("env", ["", "LDAP_LOGIN_ON_ADDITIONAL_DOMAINS=false\n", "LDAP_LOGIN_ON_ADDITIONAL_DOMAINS=\n"])
def test_additional_domains_have_no_ldap_login_by_default(tmp_path, env):
    yml, _ = render(tmp_path, env)
    assert "tinyauth-b-org:" in yml and "tinyauth-c-net:" in yml
    assert "TINYAUTH_LDAP" not in yml


@pytest.mark.parametrize("on", ["true", "TRUE", "1", "yes", "on"])
def test_switch_gives_every_separate_domain_ldap_login(tmp_path, on):
    yml, _ = render(tmp_path, f"LDAP_LOGIN_ON_ADDITIONAL_DOMAINS={on}\n")
    assert yml.count("TINYAUTH_LDAP_ADDRESS: ldap://lldap:3890") == 2  # one per separate domain
    assert yml.count("TINYAUTH_LDAP_SEARCHFILTER") == 2


def test_alias_shares_the_primary_login_and_certificate(tmp_path):
    sh(tmp_path, BASE + "ADDITIONAL_DOMAINS=Grader.A.dev,b.org\n", "render_domains")
    caddy = (tmp_path / "gateway/sites/domains.caddy").read_text()
    yml = (tmp_path / "docker-compose.domains.yml").read_text()
    assert "grader.a.dev {\n\timport /etc/caddy/tls/*.caddy\n\n\timport paper_grader tinyauth\n}" in caddy
    assert "auth.grader.a.dev" not in caddy and "tinyauth-grader-a-dev" not in yml  # no login portal of its own
    assert "auth.b.org {" in caddy and "tinyauth-b-org:" in yml


def test_only_aliases_means_no_extra_sign_in_services(tmp_path):
    sh(tmp_path, BASE + "ADDITIONAL_DOMAINS=grader.a.dev\n", "render_domains")
    assert not (tmp_path / "docker-compose.domains.yml").exists()


def test_derived_values(tmp_path):
    out = sh(tmp_path, BASE + "PUBLIC_HTTPS_PORT=443\nADDITIONAL_DOMAINS=grader.a.dev,b.org:8443,c.net\n",
             'derive_domain_settings; env | grep ^DERIVED_ | sort').stdout
    assert "DERIVED_ALLOWED_HOSTS=localhost,127.0.0.1,a.dev,grader.a.dev,b.org,c.net\n" in out
    assert "DERIVED_LDAP_ADMIN_URL=https://lldap.a.dev\n" in out  # 443 is left out of URLs
    assert "DERIVED_LOGIN_PORTAL_URL=https://auth.a.dev\n" in out
    assert "DERIVED_TINYAUTH_INSTANCES=b.org:8443=http://tinyauth-b-org:3000,c.net=http://tinyauth-c-net:3000\n" in out


def test_derived_urls_use_the_gateway_port_without_a_proxy(tmp_path):
    out = sh(tmp_path, BASE, "derive_domain_settings; echo $DERIVED_LOGIN_PORTAL_URL $DERIVED_TINYAUTH_INSTANCES.").stdout
    assert out == "https://auth.a.dev:5902 .\n"


@pytest.mark.parametrize("bad", ["a.dev", "auth.a.dev", "x.y.a.dev", "grader.a.dev:8443", "https://b.org", "b.org:99999", "b.org,b.org", "dev", "b.org/x"])
def test_bad_additional_domains_are_refused(tmp_path, bad):
    r = sh(tmp_path, BASE + f"ADDITIONAL_DOMAINS={bad}\n", "render_domains; echo NOT-STOPPED", check=False)
    assert r.returncode != 0 and "NOT-STOPPED" not in r.stdout
    assert "ADDITIONAL_DOMAINS:" in r.stderr


OLD_ENV = """# a comment
DOMAIN=a.dev
HTTPS_PORT=6000
PUBLIC_PORT=443
HTTPS_BIND=127.0.0.1
EXTRA_DOMAINS=b.org
LDAP_LOGIN_PRIMARY_ONLY=false
ALLOWED_HOSTS=localhost,127.0.0.1,a.dev,b.org,grader.a.dev,old.example.com,*.a.dev
AUTH_URL=https://auth.a.dev
LDAP_ADMIN_URL=https://lldap.a.dev:6000
TINYAUTH_INSTANCES=b.org=http://tinyauth-b-org:3000
CORS_ORIGINS=http://localhost:4321
"""


def test_old_env_is_migrated(tmp_path):
    out = sh(tmp_path, OLD_ENV, "migrate_env_names").stdout
    env = (tmp_path / ".env").read_text()
    assert env == ("# a comment\nPRIMARY_DOMAIN=a.dev\nGATEWAY_PORT=6000\nPUBLIC_HTTPS_PORT=443\nGATEWAY_BIND_ADDRESS=127.0.0.1\n"
                   "ADDITIONAL_DOMAINS=b.org,grader.a.dev\nLDAP_LOGIN_ON_ADDITIONAL_DOMAINS=true\n")
    assert "WARN ALLOWED_HOSTS: dropped old.example.com" in out and "WARN ALLOWED_HOSTS: dropped *.a.dev" in out
    sh(tmp_path, env, "migrate_env_names")  # a second run changes nothing
    assert (tmp_path / ".env").read_text() == env


def test_migration_keeps_a_new_name_already_set(tmp_path):
    sh(tmp_path, "PRIMARY_DOMAIN=new.dev\nDOMAIN=old.dev\nADDITIONAL_DOMAINS=\nEXTRA_DOMAINS=b.org\n", "migrate_env_names")
    assert (tmp_path / ".env").read_text() == "PRIMARY_DOMAIN=new.dev\nADDITIONAL_DOMAINS=b.org\n"  # an empty new line is no value
