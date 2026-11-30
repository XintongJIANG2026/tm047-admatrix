"""Start an isolated, synthetic-only demonstration on an available localhost port."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen
import webbrowser

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix='admatrix-demo-') as temporary:
        private = str((Path(temporary) / 'private').resolve())
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        env = dict(os.environ, ADMATRIX_PORT=str(port), ADMATRIX_PRIVATE_DIR=private)
        child = subprocess.Popen([sys.executable, str(ROOT / 'server/app.py')], cwd=ROOT, env=env)
        try:
            for _ in range(150):
                if child.poll() is not None:
                    raise RuntimeError('演示服务未能启动。')
                try:
                    with urlopen(base + '/api/summary', timeout=1) as response:
                        summary = json.load(response)
                    if child.poll() is not None:
                        raise RuntimeError('端口占用，请重新启动演示。')
                    break
                except OSError:
                    time.sleep(.2)
            else:
                raise RuntimeError('演示服务启动超时。')
            request = Request(base + '/api/demo-weekly',
                              data=json.dumps({'datasetId': summary['datasetId']}).encode(),
                              headers={'Content-Type': 'application/json'})
            with urlopen(request, timeout=5) as response:
                result = json.load(response)
                assert result['rows'] == 12 and '合成' in result['filename']
            with urlopen(base + '/api/material-batches', timeout=5) as response:
                context = json.load(response)
            materials = (ROOT / 'release-evidence/demo_materials.csv').read_bytes()
            headers = {'Content-Type': 'application/octet-stream', 'X-Filename': 'synthetic-materials.csv',
                       'X-Dataset-Id': result['datasetId'], 'X-Main-Context': context['contextId']}
            with urlopen(Request(base + '/api/material-batches/preview', data=materials, headers=headers), timeout=5) as response:
                preview = json.load(response)
            assert preview['canCommit']
            headers.update({'X-Preview-Id': preview['attachmentId'], 'X-Preview-Token': preview['previewToken'],
                            'X-Replaces-Attachment': preview.get('replaceAttachmentId') or ''})
            with urlopen(Request(base + '/api/material-batches/import', data=materials, headers=headers), timeout=5) as response:
                attachment = json.load(response)
                assert attachment['available'] and attachment['counts']['totalRows'] == 3
            print(f'\n独立合成演示已就绪：{base}\n不读取工作数据和模型密钥；关闭终端后清除本次演示内容。', flush=True)
            if os.environ.get('ADMATRIX_OPEN_BROWSER', '1') != '0':
                webbrowser.open(base)
            child.wait()
        except KeyboardInterrupt:
            pass
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


if __name__ == '__main__':
    main()
