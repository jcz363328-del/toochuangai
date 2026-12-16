"""Launch the standalone Toonflow server without inheriting the portal's secrets."""
import os
from pathlib import Path

from setup_toonflow import BUN, SERVER, initialize_data


if __name__ == '__main__':
    state = Path('/toonflow-state')
    os.umask(0o077)
    initialize_data(state)
    os.execve(BUN, [str(BUN), str(SERVER)], {
        'PATH': '/usr/local/bin:/usr/bin:/bin',
        'HOME': str(state),
        'NODE_ENV': 'production',
        'TOONFLOW_SERVER_PORT': '18300',
        'TOONFLOW_DATA_DIR': str(state / 'data'),
        'TOONFLOW_PROXY_KEY': (state / 'proxy.key').read_text(encoding='ascii').strip(),
    })
