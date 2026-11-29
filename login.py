import configparser
import contextlib
import getpass
import hmac
import multiprocessing
import os
import secrets
import shutil
import socket
import sys
import threading
import time
import urllib.parse
import webbrowser
from types import SimpleNamespace

import requests
from flask import Flask, request, redirect

import const
from const import colours

auths = {}  # Auth attempts. Stores data across spotify login

TOKEN_URL = "https://accounts.spotify.com/api/token"
AUTH_URL = "https://accounts.spotify.com/authorize"
_KEY_ID = "SPOTIFY_CLIENT_ID"
_KEY_SECRET = "SPOTIFY_CLIENT_SECRET"
_KEY_REDIRECT = "SPOTIFY_REDIRECT_URI"
_KEY_REFRESH = "SPOTIFY_USER_REFRESH"
_CFG_KEYS = (_KEY_ID, _KEY_SECRET, _KEY_REDIRECT, _KEY_REFRESH)


def _config_dir():
    return const.data_dir()


cfg_filename = os.path.join(_config_dir(), 'tekore_cfg.ini')
# Where older versions kept it: next to the code.
legacy_cfg_filename = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tekore_cfg.ini')
app_host = "127.0.0.1"
app_port = 5000
app_url = f'http://{app_host}:{app_port}'
login_redirect_url = f'{app_url}/callback'
dashboard_url = "https://developer.spotify.com/dashboard"

LOGIN_TIMEOUT_SECONDS = 180

# The least Spotify needs to let us read your playlists and liked songs.
login_scope = 'playlist-read-private playlist-read-collaborative user-library-read'


def _read_config(file_path, return_refresh=False):
    """Read Spotify credentials from an INI file compatible with tekore_cfg.ini."""
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str
    with open(file_path, encoding="utf-8") as f:
        cp.read_file(f)
    sec = cp["DEFAULT"]
    lower_map = {k.upper(): v for k, v in sec.items()}

    def _get(key):
        val = sec.get(key) if key in sec else lower_map.get(key)
        return val if val else None

    base = (_get(_KEY_ID), _get(_KEY_SECRET), _get(_KEY_REDIRECT))
    if return_refresh:
        return base + (_get(_KEY_REFRESH),)
    return base


def _token_request(client_id, client_secret, data):
    """Exchange credentials/code/refresh token against Spotify's token endpoint."""
    resp = requests.post(TOKEN_URL, auth=(client_id, client_secret), data=data, timeout=20)
    resp.raise_for_status()
    body = resp.json()
    return SimpleNamespace(
        access_token=body["access_token"],
        refresh_token=body.get("refresh_token"),
    )


class _UserAuth:
    """Minimal Spotify Authorization Code flow helper (replaces tekore.UserAuth)."""

    def __init__(self, client_id, client_secret, redirect_uri, scope):
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.state = secrets.token_urlsafe(24)
        qs = urllib.parse.urlencode({
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "state": self.state,
            "scope": scope,
        })
        self.url = f"{AUTH_URL}?{qs}"

    def request_token(self, code, state):
        if not hmac.compare_digest(str(state or ""), self.state):
            raise ValueError("Invalid OAuth state")
        return _token_request(
            self.client_id,
            self.client_secret,
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
            },
        )

client_prompt = f"""
{colours.HEADER}=== Configuración de Spotify (solo se hace una vez) ==={colours.ENDC}
{colours.FAIL}IMPORTANTE:{colours.ENDC} aquí NUNCA se te pide tu usuario ni tu contraseña de Spotify.

Spotify exige que cada persona cree su propia "app" gratuita; es lo que permite que este
programa lea tus playlists. Sigue estos pasos:

{colours.OKBLUE}1.{colours.ENDC} Entra a {colours.OKCYAN}{dashboard_url}{colours.ENDC} e inicia sesión con tu cuenta de Spotify.
{colours.OKBLUE}2.{colours.ENDC} Pulsa {colours.BOLD}Create app{colours.ENDC}.
{colours.OKBLUE}3.{colours.ENDC} Nombre y descripción: lo que quieras (por ejemplo "Burdamix").
{colours.OKBLUE}4.{colours.ENDC} En {colours.BOLD}Redirect URI{colours.ENDC} copia EXACTAMENTE esto y pulsa "Add":
       {colours.OKCYAN}{login_redirect_url}{colours.ENDC}
{colours.OKBLUE}5.{colours.ENDC} En "Which API/SDKs are you planning to use?" marca {colours.BOLD}Web API{colours.ENDC}.
{colours.OKBLUE}6.{colours.ENDC} Acepta los términos y pulsa {colours.BOLD}Save{colours.ENDC}.
{colours.OKBLUE}7.{colours.ENDC} Abre tu app nueva > {colours.BOLD}Settings{colours.ENDC}. Ahí verás el {colours.BOLD}Client ID{colours.ENDC} y, con "View client secret",
   el {colours.BOLD}Client secret{colours.ENDC}. Los vas a pegar a continuación.

(Spotify puede exigir que la cuenta sea Premium para apps nuevas en modo desarrollo.)
"""

permission_prompt = f"""
{colours.HEADER}=== Iniciar sesión en Spotify ==={colours.ENDC}
Spotify solo entrega el contenido de las playlists a quien inició sesión, y solo las que son TUYAS.
Se abrirá el navegador: elige tu cuenta y pulsa {colours.BOLD}Aceptar / Agree{colours.ENDC}.
Tienes {LOGIN_TIMEOUT_SECONDS // 60} minutos para hacerlo.

Pulsa {colours.OKGREEN}Enter{colours.ENDC} para continuar"""


# Token in the context of a user, can access user resources such as liked songs
def get_user_token():
    migrate_legacy_config()
    (spotifyClientId, spotifyClientSecret, _,
        refreshToken) = _read_config(cfg_filename, return_refresh=True)

    if refreshToken is None or refreshToken == '':
        raise ValueError('RefreshToken not available in tekore config file')

    return _token_request(
        spotifyClientId,
        spotifyClientSecret,
        {"grant_type": "refresh_token", "refresh_token": refreshToken},
    )


def _request_client_token(client_id, client_secret):
    return _token_request(client_id, client_secret, {"grant_type": "client_credentials"}).access_token


# Token for the app itself (no user). Enough for single tracks and albums.
def get_client_token():
    migrate_legacy_config()
    if not is_client_configured():
        do_client_login()

    (spotifyClientId, spotifyClientSecret, _) = _read_config(cfg_filename, return_refresh=False)
    return _request_client_token(spotifyClientId, spotifyClientSecret)


def is_user_logged_in():
    if not does_config_exist():
        return False

    (spotifyClientId, spotifyClientSecret, spotifyReturnUri, refreshToken) = _read_config(cfg_filename, return_refresh=True)
    return spotifyClientId is not None and spotifyClientSecret is not None and spotifyReturnUri is not None and bool(refreshToken)


def is_client_configured():
    if not does_config_exist():
        return False

    (spotifyClientId, spotifyClientSecret, spotifyReturnUri) = _read_config(cfg_filename, return_refresh=False)
    return spotifyClientId is not None and spotifyClientSecret is not None and spotifyReturnUri is not None


def migrate_legacy_config():
    """Move the config an older version left next to the code into the private folder.

    Copies, checks the copy, and only then deletes the original, so a failure can never lose it."""
    if os.path.exists(cfg_filename) or not os.path.exists(legacy_cfg_filename):
        return
    partial = cfg_filename + ".tmp"
    try:
        os.makedirs(os.path.dirname(cfg_filename), exist_ok=True)
        shutil.copy2(legacy_cfg_filename, partial)
        with open(legacy_cfg_filename, "rb") as old, open(partial, "rb") as copy:
            identical = old.read() == copy.read()
        if not identical:
            os.remove(partial)
            return
        os.replace(partial, cfg_filename)       # the new file only ever appears complete and verified
        os.remove(legacy_cfg_filename)
        _restrict_permissions()
        print(f"{colours.OKBLUE}[i] Tu configuración de Spotify ahora se guarda en una carpeta privada: {os.path.dirname(cfg_filename)}{colours.ENDC}")
    except OSError:
        pass   # keep using whatever is there; the original is only deleted after everything above worked


def _restrict_permissions():
    with contextlib.suppress(OSError):
        os.chmod(cfg_filename, 0o600)   # owner only (no effect on Windows, whose folder already is per-user)


def _write_config(values):
    os.makedirs(os.path.dirname(cfg_filename), exist_ok=True)
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str
    if os.path.exists(cfg_filename):
        with open(cfg_filename, encoding="utf-8") as f:
            cp.read_file(f)
    if isinstance(values, dict):
        updates = {k: str(v) for k, v in values.items() if v is not None}
    else:
        updates = {k: str(v) for k, v in zip(_CFG_KEYS, values) if v is not None}
    cp["DEFAULT"].update(updates)
    with open(cfg_filename, "w", encoding="utf-8") as f:
        cp.write(f)
    _restrict_permissions()


def does_config_exist():
    migrate_legacy_config()
    return os.path.exists(cfg_filename)


def _port_in_use():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((app_host, app_port)) == 0


def do_user_login():
    """Open the browser so the user can allow the app to read their playlists. Exits the program on failure."""
    if not is_client_configured():
        do_client_login()

    if _port_in_use():
        print(f"\n{colours.FAIL}El puerto {app_port} está ocupado por otro programa.{colours.ENDC} Ciérralo e inténtalo de nuevo.")
        sys.exit(1)

    input(permission_prompt)

    threading.Timer(1.25, lambda: webbrowser.open(app_url)).start()

    flask_process = multiprocessing.Process(target=start_flask)
    flask_process.start()

    deadline = time.time() + LOGIN_TIMEOUT_SECONDS
    while flask_process.is_alive() and time.time() < deadline:
        time.sleep(1)

    if flask_process.is_alive():
        flask_process.terminate()
        print(f"\n{colours.FAIL}Se acabó el tiempo sin completar el inicio de sesión.{colours.ENDC} Vuelve a ejecutar el programa.")
        sys.exit(1)

    if flask_process.exitcode != 0:
        print(f"\n{colours.FAIL}No se dio el permiso en Spotify.{colours.ENDC} Vuelve a ejecutar el programa y pulsa Aceptar.")
        sys.exit(1)

    try:
        access_token = get_user_token().access_token
        me = requests.get('https://api.spotify.com/v1/me', headers={'Authorization': f'Bearer {access_token}'}, timeout=20)
        me.raise_for_status()
        print(f"\n{colours.OKGREEN}Listo.{colours.ENDC} Sesión iniciada como {me.json().get('display_name') or me.json().get('id')}.\n")
    except Exception as e:
        print(f"\n{colours.FAIL}El inicio de sesión no quedó bien.{colours.ENDC} Vuelve a intentarlo. ({type(e).__name__}: {e})")
        sys.exit(1)


def save_client_credentials(client_id, client_secret):
    """Check a Client ID / Secret with Spotify and store them (no console). Returns an error text, or None when saved.

    Like do_client_login, it starts from an empty file: an old refresh token belongs to the previous Spotify app."""
    client_id, client_secret = (client_id or "").strip(), (client_secret or "").strip()
    if not client_id or not client_secret:
        return "Los dos datos son obligatorios."
    try:
        _request_client_token(client_id, client_secret)
    except Exception:
        return "Spotify no aceptó esos datos. Revisa que copiaste el Client ID y el Client secret completos, sin espacios."
    if os.path.exists(cfg_filename):
        os.remove(cfg_filename)
    _write_config((client_id, client_secret, login_redirect_url, None))
    return None


def run_user_login_flow(open_browser=webbrowser.open):
    """The browser login without any console prompt, for the graphical interface. Blocks until it ends (at most
    LOGIN_TIMEOUT_SECONDS). Returns (True, user name) or (False, a message for the user)."""
    if not is_client_configured():
        return False, "Primero conecta tu app de Spotify (Tutorial)."
    if _port_in_use():
        return False, f"El puerto {app_port} está ocupado por otro programa. Ciérralo e inténtalo de nuevo."

    threading.Timer(1.25, lambda: open_browser(app_url)).start()
    flask_process = _new_server()
    flask_process.start()

    deadline = time.time() + LOGIN_TIMEOUT_SECONDS
    while flask_process.is_alive() and time.time() < deadline:
        time.sleep(0.5)

    if flask_process.is_alive():
        flask_process.terminate()
        return False, "Se acabó el tiempo sin completar el inicio de sesión. Inténtalo de nuevo."
    if flask_process.exitcode != 0:
        return False, "No se dio el permiso en Spotify. Inténtalo de nuevo y pulsa Aceptar."

    try:
        access_token = get_user_token().access_token
        me = requests.get('https://api.spotify.com/v1/me', headers={'Authorization': f'Bearer {access_token}'}, timeout=20)
        me.raise_for_status()
        return True, me.json().get('display_name') or me.json().get('id') or ""
    except Exception:
        return False, "El inicio de sesión no quedó bien. Inténtalo de nuevo."


def do_client_login():
    """Guide the user through creating a Spotify app and store its Client ID / Secret (checked before saving)."""
    print(client_prompt)

    input(f"Pulsa {colours.OKGREEN}Enter{colours.ENDC} y se abrirá esa página en tu navegador (o ábrela tú): ")
    webbrowser.open(dashboard_url)

    while True:
        client_id = input(f"\n{colours.OKGREEN}Pega el Client ID{colours.ENDC}: ").strip()
        client_secret = getpass.getpass(f"{colours.OKGREEN}Pega el Client secret{colours.ENDC} (no se ve al pegar, es normal): ").strip()

        if not client_id or not client_secret:
            print(f"{colours.WARNING}Los dos datos son obligatorios.{colours.ENDC}")
            continue

        try:
            _request_client_token(client_id, client_secret)
            break
        except Exception:
            print(f"{colours.FAIL}Spotify no aceptó esos datos.{colours.ENDC} Revisa que copiaste el Client ID y el Client secret completos, sin espacios.")

    # tekore keeps the old refresh token when it is given None, and that token belongs to the previous
    # Spotify app: it would fail with the new credentials forever. Start from an empty file instead,
    # so the next playlist asks you to log in again.
    if os.path.exists(cfg_filename):
        os.remove(cfg_filename)
    _write_config((client_id, client_secret, login_redirect_url, None))
    print(f'{colours.OKGREEN}Guardado.{colours.ENDC} No tendrás que repetir esto. (Se guarda en una carpeta privada: {os.path.dirname(cfg_filename)})')


def start_flask():
    flask_app = app_factory()
    flask_app.run(app_host, app_port)


USE_THREAD_SERVER = False   # a host without multiprocessing (Android) sets this: the login server then runs in a thread
_thread_server = None


class _ThreadServer:
    """Stands in for the child process where there is none: the flow only asks it start(), is_alive(), terminate() and exitcode."""

    def __init__(self):
        self.exitcode = None
        self._server = None
        self._thread = None

    def start(self):
        global _thread_server
        from werkzeug.serving import make_server
        self._server = make_server(app_host, app_port, app_factory(), threaded=True)
        _thread_server = self
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def is_alive(self):
        return self._thread is not None and self._thread.is_alive()

    def finish(self, exit_code):
        global _thread_server
        if self.exitcode is None:
            self.exitcode = exit_code
        if _thread_server is self:
            _thread_server = None
        threading.Thread(target=self._server.shutdown, daemon=True).start()   # shutdown() waits for the loop: not from its own thread

    def terminate(self):
        self.finish(-15)


def _new_server():
    return _ThreadServer() if USE_THREAD_SERVER else multiprocessing.Process(target=start_flask)


def stop_flask(exit_code=0):
    if _thread_server is not None:
        return _thread_server.finish(exit_code)
    os._exit(exit_code)  # the parent reads this code to know whether the login worked


def app_factory() -> Flask:
    app = Flask(__name__)
    app.config['SECRET_KEY'] = os.urandom(24).hex()

    @app.route('/', methods=['GET'])
    def main():
        (spotifyClientId, spotifyClientSecret, spotifyReturnUri) = _read_config(cfg_filename, return_refresh=False)
        auth = _UserAuth(spotifyClientId, spotifyClientSecret, spotifyReturnUri, login_scope)
        auths[auth.state] = auth
        return redirect(auth.url, 307)

    @app.route('/callback', methods=['GET'])
    def login_callback():
        code = request.args.get('code', None)
        state = request.args.get('state', None)
        auth = auths.pop(state, None)

        if request.args.get('error') or not code:
            threading.Timer(2, stop_flask, args=(2,)).start()
            return '<h1>Permission denied</h1><p>You can close this window and run the program again.</p>', 400

        if auth is None:
            return 'Invalid login state!', 400

        userToken = auth.request_token(code, state)

        # Store refresh token
        new_conf = (None, None, None, userToken.refresh_token)
        _write_config(new_conf)

        return redirect('/complete')

    @app.route('/complete', methods=['GET'])
    def login_complete():
        threading.Timer(3, stop_flask).start()  # wait long enough to return the html

        return """
        <h1>Login complete!</h1>
        <br>
        <h4>Close this window to return to the application</h4>
        <script>window.close()</script>
        """

    return app
