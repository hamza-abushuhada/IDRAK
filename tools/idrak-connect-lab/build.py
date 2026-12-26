from pathlib import Path
import shutil
from cloud_verify import main as verify

root = Path(__file__).resolve().parent
shutil.copytree(root / 'public', root / 'server_assets', dirs_exist_ok=True)
verify()
