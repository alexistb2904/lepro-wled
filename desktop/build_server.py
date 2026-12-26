import subprocess
import sys
from pathlib import Path

import lepro_wled

here = Path(__file__).parent / "src-tauri" / "target"
package = Path(lepro_wled.__file__).parent
subprocess.run(
    [
        *(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--console", "--name", "lepro-wled"),
        *("--distpath", here / "server", "--workpath", here / "pyinstaller", "--specpath", here / "pyinstaller"),
        *("--add-data", f"{package / 'page'}:lepro_wled/page", "--collect-submodules", "zeroconf"),
        package / "__main__.py",
    ],
    check=True,
)
