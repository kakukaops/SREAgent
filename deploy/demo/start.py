import json
import os
import sys
from pathlib import Path

ids = json.loads(Path('/config/demo.json').read_text())
url = 'http://'+os.environ['DEMO_WEB_HOST']+':'+os.environ['N9E_PORT']
os.environ.update(SIM_PROM_ID=str(ids['prom']), SIM_ES_ID=str(ids['es']),
                  SRE_ADMIN_NIGHTINGALE_URL=url, SRE_RANK_VISUALIZATION_URL=url)
if sys.argv[1]=='admin':
    from modules.admin.src.profile_admin import main
else:
    from modules.assistant.src.tools import main
main()
