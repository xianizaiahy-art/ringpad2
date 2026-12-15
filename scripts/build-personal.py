#!/usr/bin/env python3
"""Build a personal RingPad app from the player's own Sonic Adventure 2 disc."""
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / 'build/personal'
FLYCAST_URL = 'https://github.com' + '/flyinghead/flycast.git'
MOLTENVK_URL = 'https://github.com' + '/KhronosGroup/MoltenVK/releases/download/v1.4.2/MoltenVK-all.tar'


def run(*command, cwd=ROOT):
    print('+ ' + ' '.join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], cwd=cwd, check=True)


def output(*command):
    return subprocess.check_output([str(part) for part in command], cwd=ROOT, text=True).strip()


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def flycast(lock):
    pin = lock['commit']
    path = ROOT / lock['path']
    if not (path / '.git').exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        run('git', 'clone', '--filter=blob:none', '--no-checkout', FLYCAST_URL, path)
        run('git', '-C', path, 'checkout', '--quiet', pin)
    head = output('git', '-C', path, 'rev-parse', 'HEAD')
    if head != pin:
        raise SystemExit(f'{path} is at {head}, not the pinned Flycast {pin}. Move it aside and run again.')
    if output('git', '-C', path, 'status', '--porcelain', '--untracked-files=no'):
        raise SystemExit(f'{path} has local changes; RingPad builds against an unmodified Flycast.')
    run('git', '-C', path, 'submodule', 'update', '--init', '--recursive', '--filter=blob:none')
    run('git', '-C', path, 'remote', 'set-url', '--push', 'origin', 'DISABLED')


def moltenvk(lock):
    framework = ROOT / lock['path']
    if framework.exists():
        return
    folder = ROOT / 'ref/moltenvk-all'
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / lock['asset']
    if not archive.exists() or sha256(archive) != lock['sha256']:
        run('curl', '--fail', '--location', '--silent', '--show-error', '--output', archive, MOLTENVK_URL)
    if sha256(archive) != lock['sha256']:
        raise SystemExit(f'{archive.name} does not match the pinned SHA-256 {lock["sha256"]}')
    run('tar', 'xf', archive.name, cwd=folder)
    if not framework.exists():
        raise SystemExit(f'MoltenVK xcframework missing after unpacking: {framework}')


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--gdi', required=True, type=Path, help='the .gdi with its three tracks next to it')
    parser.add_argument('--output', required=True, type=Path, help='new unsigned IPA path')
    parser.add_argument('--jobs', type=int, default=os.cpu_count() or 4)
    args = parser.parse_args()
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        parser.error('An Apple Silicon Mac with full Xcode is required.')
    result = args.output.expanduser().resolve()
    if result.exists():
        parser.error(f'Keeping the existing file: {result}')
    gdi = args.gdi.expanduser().resolve(strict=True)

    run(sys.executable, ROOT / 'scripts/verify-game.py', gdi)
    run('xcodebuild', '-version')
    run('xcrun', '--sdk', 'iphoneos', '--show-sdk-version')
    run('cmake', '--version')

    lock = json.loads((ROOT / 'dependencies.lock.json').read_text())['references']
    flycast(lock['Flycast'])
    moltenvk(lock['MoltenVK'])

    manifest, static, recomp = WORK / 'recomp-manifest.txt', WORK / 'static-manifest.txt', WORK / 'recomp'
    WORK.mkdir(parents=True, exist_ok=True)
    manifest.write_text('# ringpad-trace v1: pc nops cycles ops...\n')
    run(sys.executable, ROOT / 'scripts/recomp/discover_blocks.py', 'run', gdi,
        '--out', static, '--no-modules')
    run(sys.executable, ROOT / 'scripts/recomp/generate_blocks.py', manifest, '--manifest', manifest,
        '--out', recomp, '--static', static)

    build = WORK / 'ios'
    run('cmake', '-S', ROOT, '-B', build, '-G', 'Xcode', '-DCMAKE_SYSTEM_NAME=iOS', '-DCMAKE_OSX_SYSROOT=iphoneos',
        '-DCMAKE_BUILD_TYPE=Release', f'-DRINGPAD_RECOMP_DIR={recomp}', '-Wno-deprecated')
    run('xcodebuild', 'build', '-project', build / 'ringpad.xcodeproj', '-target', 'flycast',
        '-configuration', 'Release', '-sdk', 'iphoneos', '-jobs', args.jobs, '-quiet',
        'CODE_SIGNING_ALLOWED=NO', 'CODE_SIGNING_REQUIRED=NO')
    app = build / 'flycast/Release-iphoneos/RingPad.app'

    result.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='ringpad-', dir=result.parent) as temporary:
        staging = Path(temporary)
        shutil.copytree(app, staging / 'Payload/RingPad.app', symlinks=True)
        archive = staging / 'personal.ipa'
        run('ditto', '-c', '-k', '--norsrc', '--keepParent', staging / 'Payload', archive)
        os.link(archive, result)
    print(f'Personal unsigned IPA built: {result}')


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
