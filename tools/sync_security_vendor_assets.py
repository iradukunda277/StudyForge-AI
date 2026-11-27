"""After npm ci --ignore-scripts, sync the two security-updated browser bundles."""
import json
import shutil
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
VENDOR=ROOT/'studyforge'/'static'/'vendor'


def main():
    dependencies=json.loads((ROOT/'package.json').read_text())['dependencies']
    files={'dompurify':[('dist/purify.min.js','purify.min.js'),('LICENSE','licenses/dompurify-LICENSE.txt')],
           'katex':[('dist/katex.min.js','katex.min.js'),('dist/katex.min.css','katex.min.css'),('LICENSE','licenses/katex-LICENSE.txt')]}
    for name in files:
        package=ROOT/'node_modules'/name
        if json.loads((package/'package.json').read_text())['version']!=dependencies[name]:
            raise SystemExit(f'Unexpected {name} version; run npm ci --ignore-scripts.')
        for source,target in files[name]:shutil.copyfile(package/source,VENDOR/target)
        if name=='katex':
            for font in (package/'dist'/'fonts').iterdir():
                if font.is_file():shutil.copyfile(font,VENDOR/'fonts'/font.name)


if __name__=='__main__':main()
