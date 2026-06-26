#!/usr/bin/env python3
"""
Canvas Course Archiver v2 - Fixed duplicate courses + full link extraction
- Handles duplicate course names by appending course ID
- Fetches all module pages and extracts embedded Google Drive links
- Saves both files and all discovered external links
"""

import os
import sys
import requests
import re
from pathlib import Path
from urllib.parse import urlparse
from typing import List, Dict
import time

class CanvasArchiver:
    def __init__(self, api_key: str, canvas_url: str, output_dir: str):
        self.api_key = api_key
        self.canvas_url = canvas_url.rstrip('/')
        self.output_dir = Path(output_dir)
        self.session = requests.Session()
        self.session.headers.update({'Authorization': f'Bearer {api_key}'})
        self.all_links = {}  # {course_folder_name: {module_name: set(urls)}}
        
    def fetch_json(self, endpoint: str, params: dict = None, timeout: int = 10) -> List[Dict]:
        """Fetch paginated JSON from Canvas API."""
        all_data = []
        url = f"{self.canvas_url}/api/v1{endpoint}"
        page = 1
        
        while True:
            p = params.copy() if params else {}
            p['page'] = page
            p['per_page'] = 100
            
            try:
                resp = self.session.get(url, params=p, timeout=timeout)
                resp.raise_for_status()
            except requests.RequestException:
                return all_data
            
            data = resp.json()
            if not data:
                break
            
            all_data.extend(data if isinstance(data, list) else [data])
            
            if 'link' not in resp.headers or 'rel="next"' not in resp.headers['link']:
                break
            page += 1
            time.sleep(0.05)
        
        return all_data
    
    def sanitize_filename(self, name: str) -> str:
        """Safe filename."""
        bad = '<>:"|?*/'
        for char in bad:
            name = name.replace(char, '_')
        return name.strip()
    
    def is_external_link(self, url: str) -> bool:
        """Check if URL is external (Google Drive, etc)."""
        domains = ['docs.google.com', 'drive.google.com', 'sheets.google.com',
                   'slides.google.com', 'youtube.com', 'youtu.be', 'vimeo.com']
        try:
            domain = urlparse(url).netloc.lower()
            return any(ext in domain for ext in domains)
        except:
            return False
    
    def extract_urls_from_html(self, html: str) -> set:
        """Extract all external URLs from HTML."""
        if not html:
            return set()
        urls = re.findall(r'https?://[^\s<>"{}|\\^`\[\]]*', html)
        return set(u.rstrip('),;.:!?') for u in urls if self.is_external_link(u))
    
    def download_file(self, url: str, filepath: Path) -> bool:
        """Download single file."""
        try:
            resp = self.session.get(url, timeout=30, stream=True)
            resp.raise_for_status()
            filepath.parent.mkdir(parents=True, exist_ok=True)
            with open(filepath, 'wb') as f:
                for chunk in resp.iter_content(8192):
                    if chunk:
                        f.write(chunk)
            return True
        except Exception:
            return False
    
    def get_page_content(self, course_id: int, page_id: str) -> str:
        """Fetch Canvas page content."""
        try:
            resp = self.session.get(
                f"{self.canvas_url}/api/v1/courses/{course_id}/pages/{page_id}",
                timeout=8
            )
            resp.raise_for_status()
            return resp.json().get('body', '')
        except:
            return ''
    
    def process_file(self, course_dir: Path, file_info: Dict, module_name: str = None) -> None:
        """Download Canvas file. If module_name given, save under Files/{module_name}/."""
        url = file_info.get('url', '')
        filename = self.sanitize_filename(file_info.get('filename', 'file'))
        
        if not url or not filename:
            return
        
        if 'download' in url or file_info.get('mime_class') == 'file':
            subdir = course_dir / 'Files'
            if module_name:
                subdir = subdir / module_name
            filepath = subdir / filename
            if not filepath.exists():
                # Check if file exists in the flat Files/ root (from previous runs)
                flat_path = course_dir / 'Files' / filename
                if flat_path.exists() and flat_path != filepath:
                    filepath.parent.mkdir(parents=True, exist_ok=True)
                    flat_path.rename(filepath)
                else:
                    self.download_file(url, filepath)
    
    def process_module_item(self, course_dir: Path, course_id: int, module_name: str, item: Dict) -> None:
        """Process module item - extract files and links."""
        item_type = item.get('type', '').lower()
        title = item.get('title', 'item')
        
        if item_type == 'file':
            # Module items of type 'file' have content_id pointing to the actual file.
            # The item dict has 'url' = module item API path, not a download URL,
            # and lacks 'filename'/'mime_class'. Fetch the real file info first.
            content_id = item.get('content_id')
            if content_id:
                try:
                    file_info = self.session.get(
                        f"{self.canvas_url}/api/v1/files/{content_id}",
                        timeout=8
                    ).json()
                    self.process_file(course_dir, file_info, module_name)
                except Exception:
                    pass
        
        elif item_type == 'page':
            # Fetch page content and extract embedded links
            page_id = item.get('page_url', '').split('/')[-1]
            if page_id:
                content = self.get_page_content(course_id, page_id)
                if content:
                    links = self.extract_urls_from_html(content)
                    if links:
                        if course_dir.name not in self.all_links:
                            self.all_links[course_dir.name] = {}
                        if module_name not in self.all_links[course_dir.name]:
                            self.all_links[course_dir.name][module_name] = set()
                        self.all_links[course_dir.name][module_name].update(links)
        
        elif item_type in ['link', 'external_url', 'externalurl']:
            url = item.get('external_url', '')
            if url and self.is_external_link(url):
                if course_dir.name not in self.all_links:
                    self.all_links[course_dir.name] = {}
                if module_name not in self.all_links[course_dir.name]:
                    self.all_links[course_dir.name][module_name] = set()
                self.all_links[course_dir.name][module_name].add(url)
        
        elif item_type in ['assignment', 'discussion', 'quiz']:
            # Try to get content from item (some have embedded links)
            if 'body' in item and item['body']:
                links = self.extract_urls_from_html(item['body'])
                if links:
                    if course_dir.name not in self.all_links:
                        self.all_links[course_dir.name] = {}
                    if module_name not in self.all_links[course_dir.name]:
                        self.all_links[course_dir.name][module_name] = set()
                    self.all_links[course_dir.name][module_name].update(links)
    
    def archive_course(self, course: Dict) -> None:
        """Archive single course."""
        course_id = course['id']
        course_name = course['name']
        
        # Use course_id to ensure unique folder names for duplicate course titles
        folder_name = self.sanitize_filename(f"{course_name} [{course_id}]")
        course_dir = self.output_dir / folder_name
        
        print(f"  {course_name[:45]}", end=" ", flush=True)
        
        (course_dir / 'Files').mkdir(parents=True, exist_ok=True)
        
        # Get files
        try:
            files = self.fetch_json(f"/courses/{course_id}/files", timeout=8)
            for file_info in files:
                self.process_file(course_dir, file_info)
        except:
            pass
        
        # Get module items
        try:
            modules = self.fetch_json(f"/courses/{course_id}/modules", {'include': 'items'}, timeout=8)
            for module in modules:
                module_id = module['id']
                module_name = self.sanitize_filename(module.get('name', 'Unnamed Module'))
                items = self.fetch_json(f"/courses/{course_id}/modules/{module_id}/items", timeout=8)
                for item in items:
                    self.process_module_item(course_dir, course_id, module_name, item)
        except:
            pass
        
        print("✓")
    
    def save_links_file(self) -> None:
        """Save external links organized by module in course folders."""
        for course_name, modules in self.all_links.items():
            if modules:
                links_dir = self.output_dir / course_name / 'GoogleDrive_Links'
                links_dir.mkdir(parents=True, exist_ok=True)
                
                for module_name, urls in modules.items():
                    if urls:
                        filepath = links_dir / f"{module_name}.txt"
                        with open(filepath, 'w', encoding='utf-8') as f:
                            f.write(f"Links for: {module_name}\n")
                            f.write("=" * 70 + "\n\n")
                            for url in sorted(urls):
                                f.write(f"{url}\n\n")
    
    def archive_all(self) -> None:
        """Download all courses."""
        print("🔍 Fetching courses...")
        courses = self.fetch_json("/courses", {}, timeout=15)
        
        if not courses:
            print("❌ No courses found")
            return
        
        print(f"✓ Found {len(courses)} courses\n")
        print("📥 Archiving (extracting all links)...\n")
        
        for i, course in enumerate(courses, 1):
            print(f"[{i:2d}/{len(courses)}]", end=" ")
            try:
                self.archive_course(course)
            except Exception as e:
                print(f"❌ {str(e)[:30]}")
            time.sleep(0.05)
        
        print("\n📝 Writing links files...")
        self.save_links_file()
        
        total_links = sum(len(urls) for modules in self.all_links.values() for urls in modules.values())
        print(f"\n✅ Done!")
        print(f"  Courses: {len(courses)}")
        print(f"  Unique external links found: {total_links}")

def main():
    import argparse
    
    parser = argparse.ArgumentParser(description='Archive Canvas courses')
    parser.add_argument('--api-key', required=True)
    parser.add_argument('--canvas-url', default='https://canvas.kdg.be')
    parser.add_argument('--output', default='./archive',
                        help='Output directory (default: ./archive)')
    
    args = parser.parse_args()
    
    api_key = args.api_key or os.getenv('CANVAS_API_KEY')
    if not api_key:
        print("❌ No API key")
        sys.exit(1)
    
    archiver = CanvasArchiver(api_key, args.canvas_url, args.output)
    archiver.archive_all()

if __name__ == '__main__':
    main()
