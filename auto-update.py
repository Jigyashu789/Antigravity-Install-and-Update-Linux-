#!/usr/bin/env python3
import os
import sys
import re
import urllib.request
import gzip
import subprocess
import shutil
import signal
import tempfile

# Override with: ANTIGRAVITY_INSTALL_DIR=/path/to/install python3 auto-update.py
INSTALL_DIR = os.path.realpath(os.path.expanduser(
    os.environ.get("ANTIGRAVITY_INSTALL_DIR", "/home/jigyashu/Anti Gravity/Installation")
))
VERSION_FILE = os.path.join(INSTALL_DIR, "installed_version.txt")
LOG_FILE = os.path.join(INSTALL_DIR, "updater.log")
TEMP_TARBALL = os.path.join(INSTALL_DIR, "update.tar.gz")

# Files that belong to this repo/updater and must survive an update.
PRESERVE = {".git", ".gitignore", "README.md", "auto-update.py", "installed_version.txt",
            "antigravity-ide.desktop", "updater.log", "update.tar.gz"}

def log(message):
    msg = f"[*] {message}"
    print(msg)
    try:
        with open(LOG_FILE, "a") as lf:
            lf.write(msg + "\n")
    except Exception as e:
        print(f"Error writing to log file: {e}")

def get_installed_version():
    if os.path.exists(VERSION_FILE):
        try:
            with open(VERSION_FILE, "r") as vf:
                return vf.read().strip()
        except Exception as e:
            log(f"Failed to read version file: {e}")
    return "2.0.0"  # Default fallback if file does not exist

def fetch_gzip_url(url):
    req = urllib.request.Request(url, headers={"Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req) as response:
            content = response.read()
            if response.info().get("Content-Encoding") == "gzip":
                return gzip.decompress(content).decode("utf-8")
            return content.decode("utf-8")
    except Exception as e:
        log(f"Failed to fetch URL {url}: {e}")
        return None

def check_for_updates():
    log("Checking for updates...")
    download_html = fetch_gzip_url("https://antigravity.google/download")
    if not download_html:
        log("Could not load download page.")
        return None, None

    # Find the main script
    m_script = re.search(r'src="?(main-[a-zA-Z0-9]+\.js)"?', download_html)
    if not m_script:
        log("Could not locate main JS script on download page.")
        return None, None

    js_filename = m_script.group(1)
    js_url = f"https://antigravity.google/{js_filename}"
    log(f"Fetching updates manifest from {js_url}...")
    js_content = fetch_gzip_url(js_url)
    if not js_content:
        log("Could not load updates manifest JS.")
        return None, None

    # Search for linux-x64 IDE tar.gz download link
    m_url = re.search(r'(https://[^\'\" ]+?/linux-x64/Antigravity%20IDE\.tar\.gz)', js_content)
    if not m_url:
        log("Could not find x64 Linux IDE tarball download link in manifest.")
        return None, None

    download_url = m_url.group(1)
    m_version = re.search(r'/stable/([^/]+)/linux-x64/Antigravity%20IDE\.tar\.gz', download_url)
    if not m_version:
        log(f"Could not parse version from download URL: {download_url}")
        return None, None

    latest_version = m_version.group(1)
    return latest_version, download_url

def kill_running_instances():
    import glob
    killed = 0
    for proc_dir in glob.glob('/proc/[0-9]*'):
        pid = os.path.basename(proc_dir)
        try:
            exe_link = os.path.join(proc_dir, 'exe')
            if os.path.exists(exe_link):
                exe_path = os.readlink(exe_link)
                if exe_path.startswith(INSTALL_DIR + os.sep):
                    log(f"Stopping running process {pid} ({exe_path})...")
                    os.kill(int(pid), 9)  # Force kill to ensure files are released
                    killed += 1
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            pass
    if killed > 0:
        import time
        time.sleep(0.5)

def verify_tarball(path):
    """Read the whole archive once; a truncated or corrupt download fails here."""
    res = subprocess.run(["tar", "-tzf", path], capture_output=True, text=True)
    if res.returncode != 0:
        log(f"Downloaded archive is corrupt: {res.stderr.strip()[:300]}")
        return False
    return True


def extract_to_staging(tarball):
    """Extract into a staging dir next to the install dir (same filesystem)."""
    staging = tempfile.mkdtemp(prefix=".antigravity-staging-", dir=os.path.dirname(INSTALL_DIR))
    res = subprocess.run(["tar", "-xzf", tarball, "--strip-components=1", "-C", staging],
                         capture_output=True, text=True)
    if res.returncode != 0:
        shutil.rmtree(staging, ignore_errors=True)
        log(f"Extraction failed: {res.stderr}")
        return None
    return staging


def swap_in(staging):
    """Move each extracted entry into INSTALL_DIR with fast renames.

    The old copy of each entry is kept until every new entry is in place,
    so a failure part-way through is rolled back instead of leaving a mix
    of old and new files.
    """
    backup = tempfile.mkdtemp(prefix=".antigravity-backup-", dir=os.path.dirname(INSTALL_DIR))
    moved = []
    try:
        for name in sorted(os.listdir(staging)):
            if name in PRESERVE:
                continue
            target = os.path.join(INSTALL_DIR, name)
            if os.path.lexists(target):
                os.rename(target, os.path.join(backup, name))
            os.rename(os.path.join(staging, name), target)
            moved.append(name)
    except Exception:
        log("Swap failed; restoring previous files...")
        for name in moved:
            target = os.path.join(INSTALL_DIR, name)
            if os.path.isdir(target) and not os.path.islink(target):
                shutil.rmtree(target, ignore_errors=True)
            elif os.path.lexists(target):
                os.remove(target)
        for name in os.listdir(backup):
            os.rename(os.path.join(backup, name), os.path.join(INSTALL_DIR, name))
        shutil.rmtree(backup, ignore_errors=True)
        raise
    shutil.rmtree(backup, ignore_errors=True)
    shutil.rmtree(staging, ignore_errors=True)


def perform_update(download_url, latest_version):
    log(f"New update available: {latest_version}. Downloading...")
    try:
        # Download the tarball and verify size
        expected_size = None
        req = urllib.request.Request(download_url, headers={"Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req) as response:
            expected_size = response.headers.get("Content-Length")
            if expected_size:
                expected_size = int(expected_size)
            with open(TEMP_TARBALL, 'wb') as out_file:
                shutil.copyfileobj(response, out_file)
        
        if expected_size and os.path.exists(TEMP_TARBALL):
            actual_size = os.path.getsize(TEMP_TARBALL)
            if actual_size != expected_size:
                log(f"Download size mismatch! Expected {expected_size} bytes, got {actual_size} bytes.")
                if os.path.exists(TEMP_TARBALL):
                    os.remove(TEMP_TARBALL)
                return False

        log("Download completed successfully.")

        # Validate and unpack everything BEFORE touching the running install.
        if not verify_tarball(TEMP_TARBALL):
            os.remove(TEMP_TARBALL)
            return False
        log("Extracting update files to staging area...")
        staging = extract_to_staging(TEMP_TARBALL)
        if not staging:
            os.remove(TEMP_TARBALL)
            return False

        # Stop instances running from this install directory, then swap files in.
        kill_running_instances()
        log("Installing new files...")
        swap_in(staging)

        # Set permissions
        log("Setting executable permissions...")
        for binary in ["antigravity-ide", "bin/antigravity-ide", "chrome-sandbox", "chrome_crashpad_handler"]:
            bin_path = os.path.join(INSTALL_DIR, binary)
            if os.path.exists(bin_path):
                os.chmod(bin_path, 0o755)

        # Update version file
        with open(VERSION_FILE, "w") as vf:
            vf.write(latest_version)

        # Clean up
        if os.path.exists(TEMP_TARBALL):
            os.remove(TEMP_TARBALL)

        log(f"Antigravity IDE successfully updated to version {latest_version}!")
        return True
    except Exception as e:
        log(f"Error during update process: {e}")
        if os.path.exists(TEMP_TARBALL):
            os.remove(TEMP_TARBALL)
        return False

def main():
    # Killing the IDE can close the terminal this script was started from.
    # Ignore the resulting SIGHUP so the update is never interrupted mid-way.
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    if not os.path.isdir(INSTALL_DIR):
        log(f"Install directory not found: {INSTALL_DIR}")
        log("Set ANTIGRAVITY_INSTALL_DIR to your Antigravity installation folder.")
        sys.exit(1)

    installed = get_installed_version()
    log(f"Current installed version: {installed}")
    latest, download_url = check_for_updates()
    
    if not latest or not download_url:
        log("Failed to retrieve updates metadata.")
        sys.exit(1)
        
    log(f"Latest online version: {latest}")
    if latest != installed:
        success = perform_update(download_url, latest)
        if success:
            log("Update check complete. IDE updated.")
        else:
            log("Update check complete. IDE update failed.")
            sys.exit(1)
    else:
        log("Antigravity IDE is already up to date.")

if __name__ == "__main__":
    main()
