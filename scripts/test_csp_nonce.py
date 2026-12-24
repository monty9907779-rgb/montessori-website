"""Cloudflare's injected script is only allowed if script-src carries a per-request nonce."""
import importlib.util
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location('ds', Path(__file__).with_name('deploy-static.py'))
ds = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ds)

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    ds.SITE, ds.PARTS, ds.HEADERS = tmp / 'site', tmp / 'parts.conf', tmp / 'headers.conf'
    ds.SITE.mkdir()
    (ds.SITE / 'index.html').write_text('<script>1</script><style>a{}</style><p style="x:1">', encoding='utf-8')
    ds.HEADERS.write_text(
        'add_header Content-Security-Policy "default-src \'self\'; script-src \'self\' $mk_csp_script_01; '
        'script-src-attr \'none\'; style-src \'self\' $mk_csp_style_01; style-src-attr $mk_csp_attr_01; '
        'img-src \'self\'; connect-src \'self\'" always;\n')
    ds.refresh_csp()
    ds.refresh_csp()  # running twice must not duplicate the nonce
    out = ds.HEADERS.read_text()
    assert out.count("'nonce-$request_id'") == 1, out
    assert "script-src 'nonce-$request_id' 'self' $mk_csp_script_01;" in out, out
    assert "script-src-attr 'none';" in out, out
print('ok')
