"""Serve the packaged application from Docker on a loopback-published port."""

import json
import os
from http.server import ThreadingHTTPServer

from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    mode = os.environ.get('ADMATRIX_MODE', 'demo')
    if mode not in {'demo', 'work'}:
        raise ValueError('ADMATRIX_MODE must be demo or work')
    if mode == 'demo':
        with TemporaryDirectory(prefix='admatrix-container-') as private_dir:
            os.environ['ADMATRIX_PRIVATE_DIR'] = str(Path(private_dir) / 'private')
            serve(mode)
    else:
        serve(mode)


def serve(mode):
    import app

    if mode == 'demo':
        from material_batches import parse_attachment
        from period_data import PeriodDataset

        fixtures = app.ROOT / 'release-evidence'
        metadata = json.loads((fixtures / 'demo_metadata.json').read_text(encoding='utf-8'))
        dataset = PeriodDataset.from_tsv((fixtures / 'demo_weekly.tsv').read_bytes(), **metadata)
        attachment = parse_attachment(
            (fixtures / 'demo_materials.csv').read_bytes(), 'synthetic-materials.csv', dataset.dataset_id
        )
        app.DATA = dataset
        app.MATERIALS = (app.material_context_id(dataset), attachment)

    with ThreadingHTTPServer(('0.0.0.0', 8765), app.Handler) as server:
        print(f'AdMatrix ({mode}): port 8765', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
