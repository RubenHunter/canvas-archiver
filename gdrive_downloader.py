#!/usr/bin/env python3 -u
"""
Google Drive Downloader for Canvas Archive
- Downloads all Google Drive links extracted by canvas_archiver.py
- Exports Docs→docx, Slides→pptx, Sheets→xlsx
- Deduplicates: downloads once to _shared_files/, symlinks from modules
- Resume-safe via manifest.json
- Requires credentials.json from Google Cloud Console (OAuth 2.0 Desktop)
"""

import os
import sys
import re
import json
import time
import pickle
import argparse
from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict
from urllib.parse import urlparse

from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload
import io

SCOPES = ['https://www.googleapis.com/auth/drive.readonly']

EXPORT_MAP = {
    'application/vnd.google-apps.document': {
        'export_mime': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'ext': '.docx'
    },
    'application/vnd.google-apps.presentation': {
        'export_mime': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
        'ext': '.pptx'
    },
    'application/vnd.google-apps.spreadsheet': {
        'export_mime': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'ext': '.xlsx'
    },
}

GOOGLE_WORKSPACE_MIMES = set(EXPORT_MAP.keys())

FILE_ID_RE = re.compile(r'/d/([a-zA-Z0-9_-]{25,50})/')
ID_PARAM_RE = re.compile(r'[?&]id=([a-zA-Z0-9_-]{25,50})')

CREDENTIALS_PATH = None
TOKEN_PATH = None
MANIFEST_PATH = None
SHARED_DIR = None


def extract_file_id(url):
    """Extract Google Drive file ID from URL."""
    m = FILE_ID_RE.search(url)
    if m:
        return m.group(1)
    m = ID_PARAM_RE.search(url)
    if m:
        return m.group(1)
    return None


def sanitize_filename(name, max_len=200):
    """Sanitize filename: remove/replace bad chars, truncate long names."""
    if not name:
        return 'untitled'
    bad = '<>:"/\\|?*'
    for c in bad:
        name = name.replace(c, '_')
    name = name.strip().strip('.')
    if not name:
        return 'untitled'
    if len(name) > max_len:
        base, ext = os.path.splitext(name)
        name = base[:max_len - len(ext)] + ext
    return name


def get_extension_from_mime(mime_type):
    """Guess file extension from MIME type for raw downloads."""
    mime_to_ext = {
        'application/pdf': '.pdf',
        'application/zip': '.zip',
        'application/x-rar-compressed': '.rar',
        'application/x-7z-compressed': '.7z',
        'application/vnd.ms-excel': '.xls',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': '.xlsx',
        'application/msword': '.doc',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document': '.docx',
        'application/vnd.ms-powerpoint': '.ppt',
        'application/vnd.openxmlformats-officedocument.presentationml.presentation': '.pptx',
        'text/plain': '.txt',
        'text/csv': '.csv',
        'image/jpeg': '.jpg',
        'image/png': '.png',
        'image/gif': '.gif',
        'image/svg+xml': '.svg',
        'video/mp4': '.mp4',
        'audio/mpeg': '.mp3',
        'application/json': '.json',
        'application/xml': '.xml',
        'text/html': '.html',
    }
    return mime_to_ext.get(mime_type, '')


def parse_links(base_dir):
    """Walk all GoogleDrive_Links/*.txt files, extract file IDs with context.
    Returns: {file_id: {'courses': [(course_name, module_name)], 'url': str}}
    """
    links_dir = Path(base_dir)
    file_map = defaultdict(lambda: {'courses': [], 'url': ''})

    txt_files = list(links_dir.rglob('GoogleDrive_Links/*.txt'))
    if not txt_files:
        print('  No GoogleDrive_Links/*.txt files found.')
        return file_map

    for txt_path in sorted(txt_files):
        module_name = txt_path.stem
        course_name = txt_path.parent.parent.name
        course_basename = course_name.split(' [')[0] if ' [' in course_name else course_name

        try:
            content = txt_path.read_text(encoding='utf-8')
        except Exception:
            continue

        for line in content.splitlines():
            file_id = extract_file_id(line)
            if file_id:
                file_map[file_id]['courses'].append((course_name, module_name))
                if not file_map[file_id]['url']:
                    file_map[file_id]['url'] = line.strip()

    return file_map


def authenticate():
    """OAuth 2.0 flow: credentials.json → token.pickle."""
    creds = None

    if TOKEN_PATH.exists():
        with open(TOKEN_PATH, 'rb') as token:
            creds = pickle.load(token)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                str(CREDENTIALS_PATH), SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_PATH, 'wb') as token:
            pickle.dump(creds, token)

    return creds


def build_drive_service(creds):
    """Build Google Drive API v3 service."""
    return build('drive', 'v3', credentials=creds)


def load_manifest():
    """Load manifest.json or return empty dict."""
    if MANIFEST_PATH.exists():
        try:
            with open(MANIFEST_PATH, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_manifest(manifest):
    """Save manifest.json."""
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(MANIFEST_PATH, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)


def get_file_metadata(service, file_id, retries=3):
    """Get file metadata from Drive API with retry on transient errors."""
    for attempt in range(retries):
        try:
            return service.files().get(
                fileId=file_id,
                fields='id,name,mimeType,size',
                supportsAllDrives=True
            ).execute()
        except HttpError as e:
            if e.resp.status == 404:
                return None
            if e.resp.status == 403:
                if attempt < retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise
            if e.resp.status in (429, 500, 503):
                if attempt < retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise
            raise
        except Exception:
            if attempt < retries - 1:
                time.sleep(2)
                continue
            raise
    return None


def download_file(service, file_id, dest_path, retries=3):
    """Download raw file from Drive."""
    for attempt in range(retries):
        try:
            request = service.files().get_media(fileId=file_id)
            request.uri += '&supportsAllDrives=true'
            fh = io.BytesIO()
            downloader = MediaIoBaseDownload(fh, request)
            done = False
            while not done:
                status, done = downloader.next_chunk()
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            with open(dest_path, 'wb') as f:
                f.write(fh.getvalue())
            return True
        except HttpError as e:
            if e.resp.status in (429, 500, 503) and attempt < retries - 1:
                wait = 2 ** attempt
                time.sleep(wait)
                continue
            raise
        except Exception:
            if attempt < retries - 1:
                time.sleep(2)
                continue
            raise
    return False


def export_file(service, file_id, export_mime, dest_path, retries=3):
    """Export Google Workspace file to Office format."""
    for attempt in range(retries):
        try:
            request = service.files().export_media(
                fileId=file_id,
                mimeType=export_mime,
            )
            request.uri += '&supportsAllDrives=true'
            fh = io.BytesIO()
            downloader = MediaIoBaseDownload(fh, request)
            done = False
            while not done:
                status, done = downloader.next_chunk()
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            with open(dest_path, 'wb') as f:
                f.write(fh.getvalue())
            return True
        except HttpError as e:
            if e.resp.status in (429, 500, 503) and attempt < retries - 1:
                wait = 2 ** attempt
                time.sleep(wait)
                continue
            raise
        except Exception:
            if attempt < retries - 1:
                time.sleep(2)
                continue
            raise
    return False


def create_symlink(src, dst):
    """Create relative symlink. On failure, fall back to copy."""
    if dst.exists() or dst.is_symlink():
        return 'exists'

    dst.parent.mkdir(parents=True, exist_ok=True)

    try:
        rel_src = os.path.relpath(src, dst.parent)
        os.symlink(rel_src, dst)
        return 'symlink'
    except OSError:
        import shutil
        shutil.copy2(src, dst)
        return 'copy'


def process_file(service, file_id, file_info, file_map, manifest,
                 force=False, delay=1.0):
    """Download/export a single file and return its shared filename."""
    file_id_dir = SHARED_DIR / file_id

    if file_id in manifest and not force:
        entry = manifest[file_id]
        existing = file_id_dir / entry.get('filename', 'file')
        if existing.exists():
            return existing, 'skip'
        else:
            pass

    try:
        meta = get_file_metadata(service, file_id)
    except HttpError as e:
        return None, f'err_meta_{e.resp.status}'
    except Exception as e:
        return None, f'err_meta_{str(e)[:40]}'

    if not meta:
        return None, 'err_404'

    name = sanitize_filename(meta.get('name', 'untitled'))
    mime_type = meta.get('mimeType', '')

    result = None

    try:
        if mime_type in GOOGLE_WORKSPACE_MIMES:
            export_info = EXPORT_MAP[mime_type]
            export_ext = export_info['ext']
            filename = name + export_ext
            dest = file_id_dir / filename
            ok = export_file(service, file_id, export_info['export_mime'], dest)
            result = ('export', export_ext)
        else:
            ext = get_extension_from_mime(mime_type)
            if ext and not name.lower().endswith(ext):
                filename = name + ext
            else:
                filename = name
            dest = file_id_dir / filename
            ok = download_file(service, file_id, dest)
            result = ('download', ext if ext else '')

        if ok:
            manifest[file_id] = {
                'filename': filename,
                'name': meta.get('name', name),
                'mimeType': mime_type,
                'action': result[0],
                'downloaded_at': datetime.now(timezone.utc).isoformat(),
                'modules': [' > '.join(c) for c in file_map[file_id]['courses']],
            }
            return dest, result[0]
        else:
            return None, 'err_download'

    except HttpError as e:
        status = e.resp.status
        if status == 404:
            return None, 'err_404'
        elif status == 403:
            return None, 'err_403'
        else:
            return None, f'err_{status}'
    except Exception as e:
        return None, f'err_{str(e)[:40]}'

    return None, 'err_unknown'


def main():
    global CREDENTIALS_PATH, TOKEN_PATH, MANIFEST_PATH, SHARED_DIR

    parser = argparse.ArgumentParser(description='Download Google Drive files from Canvas archive links')
    parser.add_argument('--dir', default='/home/ruben/Documents/Canvas_Archive',
                        help='Canvas archive base directory')
    parser.add_argument('--dry-run', action='store_true',
                        help='Parse links only, show summary, no downloads')
    parser.add_argument('--force', action='store_true',
                        help='Re-download even if already in manifest')
    parser.add_argument('--delay', type=float, default=0.5,
                        help='Delay between API calls in seconds (default: 0.5)')
    args = parser.parse_args()

    base = Path(args.dir).resolve()

    CREDENTIALS_PATH = base / 'credentials.json'
    TOKEN_PATH = base / 'token.pickle'
    SHARED_DIR = base / '_shared_files'
    MANIFEST_PATH = SHARED_DIR / 'manifest.json'

    SHARED_DIR.mkdir(parents=True, exist_ok=True)

    if not CREDENTIALS_PATH.exists():
        print(f'  credentials.json not found at {CREDENTIALS_PATH}')
        print('  Place your OAuth 2.0 Client credentials.json there first.')
        sys.exit(1)

    print('🔍 Parsing Google Drive links...')
    file_map = parse_links(base)

    if not file_map:
        print('  No Google Drive links found. Run canvas_archiver.py first.')
        sys.exit(1)

    unique_ids = len(file_map)
    total_refs = sum(len(v['courses']) for v in file_map.values())
    dup_count = total_refs - unique_ids

    print(f'  {unique_ids} unique file IDs from {total_refs} links')
    if dup_count:
        print(f'  {dup_count} duplicate references (will be symlinked)')

    if args.dry_run:
        print('\n📋 File inventory:')
        google = sum(1 for v in file_map.values()
                     if 'docs.google.com' in v.get('url', ''))
        drive = sum(1 for v in file_map.values()
                    if 'drive.google.com' in v.get('url', ''))
        print(f'  Google Docs/Slides/Sheets: {google}')
        print(f'  Drive files: {drive}')
        print(f'  Total unique: {unique_ids}')
        return

    print('\n🔑 Authenticating...')
    try:
        creds = authenticate()
    except Exception as e:
        print(f'  Authentication failed: {e}')
        print('  Delete token.pickle and retry if credentials changed.')
        sys.exit(1)

    print('✓ Authenticated')

    service = build_drive_service(creds)
    manifest = load_manifest()

    print(f'\n📥 Processing {unique_ids} files (delay: {args.delay}s)...\n')

    stats = {'export': 0, 'download': 0, 'skip': 0, 'error': 0, 'error_details': []}
    processed = 0
    last_save = 0

    for i, (file_id, info) in enumerate(sorted(file_map.items()), 1):
        module_preview = ' > '.join(info['courses'][0][:2]) if info['courses'] else file_id
        module_preview = module_preview[:80]

        prefix = f'[{i:4d}/{unique_ids}]'
        line = f'{prefix} {module_preview}'

        dest, action = process_file(
            service, file_id, info, file_map, manifest,
            force=args.force, delay=args.delay
        )

        if action == 'skip':
            stats['skip'] += 1
            print(f'{line.ljust(100)}  —  skip')
        elif action == 'download':
            stats['download'] += 1
            print(f'{line.ljust(100)}  ✓  raw')
        elif action == 'export':
            stats['export'] += 1
            print(f'{line.ljust(100)}  ✓  export')
        elif action and action.startswith('err_403'):
            stats['error'] += 1
            stats['error_details'].append((file_id, module_preview, 'No access (403)'))
            print(f'{line.ljust(100)}  ⚠  no access')
        elif action and action.startswith('err_404'):
            stats['error'] += 1
            stats['error_details'].append((file_id, module_preview, 'Not found (404)'))
            print(f'{line.ljust(100)}  ⚠  not found')
        elif action and action.startswith('err'):
            stats['error'] += 1
            err_msg = action[4:]
            stats['error_details'].append((file_id, module_preview, err_msg))
            print(f'{line.ljust(100)}  ⚠  {err_msg}')
        else:
            stats['error'] += 1
            stats['error_details'].append((file_id, module_preview, str(action)))
            print(f'{line.ljust(100)}  ⚠  unknown')

        if time.time() - last_save > 30 or i == unique_ids:
            save_manifest(manifest)
            last_save = time.time()

        if i < unique_ids:
            time.sleep(args.delay)

    save_manifest(manifest)

    print(f'\n📁 Creating symlinks in course folders...')
    symlink_count = 0
    symlink_skip = 0
    for file_id, info in file_map.items():
        if file_id not in manifest:
            continue

        entry = manifest[file_id]
        src = SHARED_DIR / file_id / entry['filename']
        if not src.exists():
            continue

        for course_name, module_name in info['courses']:
            module_dir = base / course_name / 'GoogleDrive_Files' / module_name
            dst = module_dir / entry['filename']
            action = create_symlink(src, dst)
            if action == 'symlink':
                symlink_count += 1
            else:
                symlink_skip += 1

    print(f'  Symlinks created: {symlink_count}')
    if symlink_skip:
        print(f'  Already existed: {symlink_skip}')

    print(f'\n✅ Done!')
    print(f'  Exported (docs/slides/sheets): {stats["export"]}')
    print(f'  Downloaded raw: {stats["download"]}')
    print(f'  Skipped (already done): {stats["skip"]}')
    print(f'  Failed: {stats["error"]}')
    print(f'  Total unique: {unique_ids}')

    if stats['error_details']:
        log_path = base / 'gdrive_errors.log'
        with open(log_path, 'w', encoding='utf-8') as f:
            for fid, name, err in stats['error_details']:
                f.write(f'{fid}  {name}  {err}\n')
        print(f'  Error log: {log_path}')

    if stats['error'] > 0:
        print('\n💡 Tip: "No access (403)" errors usually mean:')
        print('   1. OAuth consent screen still propagating (wait ~30 min)')
        print('   2. File is not shared with your @student.kdg.be account')
        print('   3. Test user email in consent screen does not match')


if __name__ == '__main__':
    main()
