# shellcheck shell=sh
# Sourced by run.sh (never run on its own): the domains the app is served on, everything derived from them, and ./run.sh domains.
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.
#
# Two settings in .env say where the app lives; NOTHING else about domains is kept in .env (see .env.example for the formats):
#   PRIMARY_DOMAIN       the main domain: the app at <it>, the login portal at auth.<it>, user management (LLDAP) at lldap.<it>
#   ADDITIONAL_DOMAINS   more names for the same app, comma-separated. Each entry is one of two kinds, told apart by its name:
#     - an ALIAS: one label below PRIMARY_DOMAIN (grader.<primary>). Same login and certificate as the primary domain; just another address.
#     - a SEPARATE domain: anything else (grader.other.org, optionally :port). Tinyauth's login cookie can't span unrelated domains, so each gets
#       its own login portal auth.<name>, run by its own Tinyauth (tinyauth-<name>), and its own certificate. Same users, app and published port.
#
# Derived on every run, never written to .env (so they can't go stale or disagree with the two settings above); run.sh exports them for compose:
#   DERIVED_LOGIN_PORTAL_URL     https://auth.<primary>[:port]: where Tinyauth sends people to sign in
#   DERIVED_LDAP_ADMIN_URL       https://lldap.<primary>[:port]: the Admin page's "Manage in LLDAP" link
#   DERIVED_TINYAUTH_INSTANCES   host=url,...: which Tinyauth the API asks for a visitor on each separate domain (the primary's is the default)
#   DERIVED_ALLOWED_HOSTS        the hostnames the web app accepts form posts for (its cross-site check): localhost + every domain above
# Generated files (never edited by hand):
#   gateway/sites/domains.caddy      Caddy sites of the additional domains (imported by gateway/Caddyfile)
#   docker-compose.domains.yml       the tinyauth-<name> services of the separate domains (added with -f; removed when there are none)
#
# Ports: GATEWAY_PORT is where the gateway is published on THIS machine. People may reach it on another port when a proxy sits in front:
# PUBLIC_HTTPS_PORT (default GATEWAY_PORT) for the primary domain and its aliases, ":port" on a separate domain's entry (default
# PUBLIC_HTTPS_PORT). Port 443 is left out of URLs.

port_suffix() { case "$1" in ""|443) ;; *) printf ':%s' "$1" ;; esac; }

domain_names() { o=""; for x in $1; do o="$o ${x%%:*}"; done; printf '%s' "${o# }"; }  # "a.org:8443 b.com" -> "a.org b.com"

primary_domain() { env_get PRIMARY_DOMAIN | tr 'A-Z' 'a-z'; }

public_port() { p=$(env_get PUBLIC_HTTPS_PORT); [ -n "$p" ] || p=$(env_get GATEWAY_PORT); printf '%s' "${p:-5904}"; }  # the port people type

is_alias() { # is_alias NAME: NAME is exactly one label below PRIMARY_DOMAIN
  case "$1" in *".$(primary_domain)") ;; *) return 1 ;; esac
  case "${1%".$(primary_domain)"}" in *.*) return 1 ;; esac
}

normalize_additional_domains() { # normalize_additional_domains RAW: the cleaned, space-separated name[:port] list; dies on a bad entry
  primary=$(primary_domain); out=""; seen=""
  for raw in $(printf '%s' "$1" | tr ',' ' ' | tr 'A-Z' 'a-z'); do
    e=${raw%%:*}; port=""
    bad() { die "ADDITIONAL_DOMAINS: '$raw' $1"; }
    case "$raw" in *:*) port=${raw#*:}
      case "$port" in ""|*[!0-9]*) bad "has a bad port (use name:port, for example grader.other.org:443)" ;; esac
      [ "$port" -ge 1 ] && [ "$port" -le 65535 ] || bad "has a port out of range" ;;
    esac
    case "$e" in
      ""|*[!a-z0-9.-]*|.*|*.|*..*|-*|*-|*.-*|*-.*) bad "is not a valid domain name (no https://, no path)" ;;
      *.*) ;;
      *) bad "needs at least two labels (for example grader.other.org)" ;;
    esac
    case "$e" in
      "$primary") bad "is already PRIMARY_DOMAIN" ;;
      "auth.$primary"|"lldap.$primary") bad "is taken: it is the login portal / user management of PRIMARY_DOMAIN" ;;
      *".$primary")
        is_alias "$e" || bad "is more than one level below PRIMARY_DOMAIN ($primary): its certificate covers only *.$primary, so use one label (name.$primary)"
        [ -z "$port" ] || bad "is an alias of PRIMARY_DOMAIN, so it uses the primary's port: leave the :port off" ;;
    esac
    case "$primary" in *".$e") bad "contains PRIMARY_DOMAIN ($primary); they would share one login cookie. Make '$e' the PRIMARY_DOMAIN and list $primary here instead" ;; esac
    case " $seen " in *" $e "*) bad "is listed twice" ;; esac
    seen="$seen $e"; out="$out $e${port:+:$port}"
  done
  printf '%s' "${out# }"
}

additional_domains() { normalize_additional_domains "$(env_get ADDITIONAL_DOMAINS)"; }  # every entry, cleaned
alias_domains() { for x in $(additional_domains); do ! is_alias "$x" || printf '%s ' "$x"; done; }  # aliases of the primary
separate_domains() { for x in $(additional_domains); do is_alias "${x%%:*}" || printf '%s ' "$x"; done; }  # name[:port], own login each

# a.org -> a-org: the name suffix of that domain's sign-in service and container (<project>-sso-a-org)
slug() { printf '%s' "$1" | tr '.' '-'; }

render_domains() {
  COMPOSE_FILES=""
  mkdir -p gateway/sites  # bind-mount source must exist
  # Checked here by a direct call: a bad entry must stop run.sh, and die inside $(...) would only end that subshell.
  normalize_additional_domains "$(env_get ADDITIONAL_DOMAINS)" > /dev/null
  aliases=$(alias_domains); list=$(separate_domains)
  defp=$(public_port)
  caddy=gateway/sites/domains.caddy
  yml=docker-compose.domains.yml
  {
    echo "# Generated by run.sh from ADDITIONAL_DOMAINS in .env. Do not edit."
    for e in $aliases; do  # another address for the primary site: its certificate (*.primary) and its Tinyauth
      printf '\n%s {\n\timport /etc/caddy/tls/*.caddy\n\n\timport paper_grader tinyauth\n}\n' "$e"
    done
    for item in $list; do
      e=${item%%:*}; s=$(slug "$e")
      printf '\n%s {\n\timport /etc/caddy/tls/%s/tls.caddy\n\n\timport paper_grader tinyauth-%s\n}\n' "$e" "$e" "$s"
      printf '\nauth.%s {\n\timport /etc/caddy/tls/%s/tls.caddy\n\n\timport login_assets\n\n\thandle {\n\t\treverse_proxy tinyauth-%s:3000\n\t}\n}\n' "$e" "$e" "$s"
    done
  } > "$caddy"
  if [ -z "$list" ]; then rm -f "$yml"; return 0; fi
  # LDAP_LOGIN_ON_ADDITIONAL_DOMAINS (default false): the separate domains' sign-in services get no LDAP settings, so Tinyauth offers no LDAP
  # login there (only Google / TINYAUTH_USERS, if configured). true: they offer LDAP like the primary domain. Aliases always share the primary's.
  case "$(env_get LDAP_LOGIN_ON_ADDITIONAL_DOMAINS | tr 'A-Z' 'a-z')" in true|1|yes|on) ldap_extra=1 ;; *) ldap_extra=0 ;; esac
  {
    echo "# Generated by run.sh from ADDITIONAL_DOMAINS in .env. Do not edit. Keep each service in step with \`tinyauth\` in docker-compose.yml."
    echo "services:"
    for item in $list; do
      e=${item%%:*}; ep=${item#*:}; [ "$ep" != "$item" ] || ep=$defp  # the port people use on this domain
      s=$(slug "$e")
      cat <<YML
  tinyauth-$s:
    container_name: \${PROJECT_NAME:-papergrader}-sso-$s
    image: ghcr.io/tinyauthapp/tinyauth:\${TINYAUTH_VERSION:-v5.2.0}
    environment:
      TINYAUTH_APPURL: https://auth.$e$(port_suffix "$ep")
      TINYAUTH_AUTH_SECURECOOKIE: "true"
      TINYAUTH_UI_TITLE: \${LOGIN_TITLE:-Paper Grader}
      TINYAUTH_UI_BACKGROUNDIMAGE: \${LOGIN_BACKGROUND:-/background.webp}
      TINYAUTH_UI_FORGOTPASSWORDMESSAGE: \${LOGIN_FORGOT_MESSAGE:-Ask the administrator to reset your password.}
      TINYAUTH_AUTH_USERS: \${TINYAUTH_USERS:-}
      TINYAUTH_OAUTH_PROVIDERS_GOOGLE_CLIENTID: \${GOOGLE_CLIENT_ID:-}
      TINYAUTH_OAUTH_PROVIDERS_GOOGLE_CLIENTSECRET: \${GOOGLE_CLIENT_SECRET:-}
      TINYAUTH_OAUTH_WHITELIST: \${OAUTH_WHITELIST:-}
YML
      if [ "$ldap_extra" = 1 ]; then cat <<YML
      TINYAUTH_LDAP_ADDRESS: ldap://lldap:3890
      TINYAUTH_LDAP_BINDDN: uid=\${LDAP_OBSERVER_USER:-tinyauth_observer},ou=people,\${LDAP_BASE_DN:-dc=example,dc=com}
      TINYAUTH_LDAP_BINDPASSWORD: \${LDAP_OBSERVER_PASSWORD:-}
      TINYAUTH_LDAP_BASEDN: \${LDAP_BASE_DN:-dc=example,dc=com}
      TINYAUTH_LDAP_SEARCHFILTER: (uid=%s)
      TINYAUTH_LDAP_INSECURE: "true"
YML
      fi
      cat <<YML
    networks: [default, edge]
    tmpfs: [/data]
    depends_on:
      lldap:
        condition: service_healthy
    restart: unless-stopped

YML
    done
    # Caddy has to resolve tinyauth-<domain> when it starts, so it waits for them (they are long-running, never one-shots).
    echo "  caddy:"
    echo "    depends_on:"
    for item in $list; do printf '      tinyauth-%s:\n        condition: service_started\n' "$(slug "${item%%:*}")"; done
  } > "$yml"
  COMPOSE_FILES="-f docker-compose.yml -f $yml"
}

# The values derived from the domain settings (see the top of this file), exported for every compose call of this run.
derive_domain_settings() {
  d=$(primary_domain); pp=$(public_port)
  case "$pp" in *[!0-9]*) die "PUBLIC_HTTPS_PORT / GATEWAY_PORT in .env must be a port number (found '$pp')" ;; esac
  DERIVED_LOGIN_PORTAL_URL="https://auth.$d$(port_suffix "$pp")"
  DERIVED_LDAP_ADMIN_URL="https://lldap.$d$(port_suffix "$pp")"
  # The API picks the Tinyauth of the domain the person used (their login cookie belongs to it), keyed by the host as the browser sends it.
  instances=""
  for item in $(separate_domains); do
    e=${item%%:*}; ep=${item#*:}; [ "$ep" != "$item" ] || ep=$pp
    instances="$instances,$e$(port_suffix "$ep")=http://tinyauth-$(slug "$e"):3000"
  done
  DERIVED_TINYAUTH_INSTANCES=${instances#,}
  hosts="localhost,127.0.0.1,$d"
  for e in $(domain_names "$(additional_domains)"); do hosts="$hosts,$e"; done
  DERIVED_ALLOWED_HOSTS=$hosts
  export DERIVED_LOGIN_PORTAL_URL DERIVED_LDAP_ADMIN_URL DERIVED_TINYAUTH_INSTANCES DERIVED_ALLOWED_HOSTS
}

# ./run.sh domains list|add|remove|set: edits ADDITIONAL_DOMAINS, then restarts so the gateway, certificates and sign-in services follow.
domains_cmd() {
  cur=$(env_get ADDITIONAL_DOMAINS)
  case "${1:-list}" in
    list) step "Domains"
          ok "Primary domain       ${BD}$(primary_domain)${R}   (login auth.$(primary_domain), user management lldap.$(primary_domain))"
          [ -z "$(alias_domains)" ] || ok "Aliases              ${BD}$(alias_domains)${R}  (same login as the primary)"
          [ -z "$(separate_domains)" ] || ok "Separate domains     ${BD}$(separate_domains)${R}  (each with its own login portal)"
          [ -n "$cur" ] || info "Additional domains   none (add one: ./run.sh domains add grader.other.org)"
          return 0 ;;
    add) [ -n "${2:-}" ] || die "usage: ./run.sh domains add NAME[:port]"
         normalize_additional_domains "${cur:+$cur,}$2" > /dev/null  # a direct call, so a bad name stops here (die in $(...) would not)
         new=$(normalize_additional_domains "${cur:+$cur,}$2") ;;
    remove) [ -n "${2:-}" ] || die "usage: ./run.sh domains remove NAME"
            new=""; for item in $(printf '%s' "$cur" | tr ',' ' '); do [ "${item%%:*}" = "$2" ] || new="$new,$item"; done
            new=${new#,}
            [ "$new" != "$cur" ] || die "$2 is not in ADDITIONAL_DOMAINS (./run.sh domains list)" ;;
    set) normalize_additional_domains "${2:-}" > /dev/null; new=$(normalize_additional_domains "${2:-}") ;;
    *) die "usage: ./run.sh domains [list | add NAME[:port] | remove NAME | set A,B]   (set with nothing removes them all)" ;;
  esac
  legacy_guard
  setenv ADDITIONAL_DOMAINS "$(printf '%s' "$new" | tr ' ' ',')"
  step "Domains"
  ok "Additional domains are now: ${BD}${new:-none}${R}"
  render_domains
  derive_domain_settings
  do_down && do_up
}
