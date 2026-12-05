import hashlib, os, pathlib
base = pathlib.Path('benchmark/archive/v1/results')
out_path = pathlib.Path('benchmark/archive/v1/SHA256SUMS')
with out_path.open('w', encoding='utf-8') as out:
    for path in sorted(base.rglob('*')):
        if path.is_file():
            h = hashlib.sha256()
            with path.open('rb') as f:
                while True:
                    chunk = f.read(8192)
                    if not chunk:
                        break
                    h.update(chunk)
            out.write(f"{h.hexdigest()}  {str(path)}\n")
print('Done')
