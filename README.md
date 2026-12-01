# Antigravity IDE: Auto-Updater Fix & Repair Documentation

This repository documents a detailed root cause analysis, architecture, and resolution for a crash where the Antigravity IDE failed to start with a Segmentation Fault (Exit Code 139) on Linux after an auto-update attempt.

---

## 🔍 Root Cause Analysis (RCA)

When attempting to auto-update from version `2.0.0` to `2.1.1-6123990880747520`, two critical bugs in the updater script (`auto-update.py`) caused the installation to break.

### 1. The Single-Instance / Process Overkill Problem
The updater script previously executed a global command to stop the IDE before extracting files:
```python
subprocess.run(["pkill", "-f", "antigravity-ide"])
```
* **The Bug**: Since this matches any process with `antigravity-ide` in its command line, it immediately killed the active IDE instance the user was running.
* **The Consequence**: If the updater script was running as a child process of that IDE (e.g., inside an integrated terminal session), terminating the IDE sent a `SIGHUP`/`SIGKILL` to the terminal and the updater script itself. The updater was killed **mid-extraction** of the update tarball.

### 2. Unverified Network Downloads
The download code used Python's `urllib` and `shutil` libraries to copy the remote file stream:
```python
with urllib.request.urlopen(download_url) as response, open(TEMP_TARBALL, 'wb') as out_file:
    shutil.copyfileobj(response, out_file)
```
* **The Bug**: If the connection was closed prematurely by the server or network, `shutil.copyfileobj` would finish silently without throwing an exception.
* **The Consequence**: The script assumed the download completed successfully. A truncated, corrupted `update.tar.gz` archive (200MB vs the expected 232MB) was passed directly to the extractor.

### The Failure Cascade
```mermaid
graph TD
    A[Start Update Script] --> B[Download update.tar.gz]
    B -->|Silent Premature EOF| C[Truncated 200MB Archive saved]
    C --> D[Run global pkill -f antigravity-ide]
    D -->|Kills active IDE| E[Terminal Session Terminated]
    E -->|SIGHUP sent to updater| F[Updater killed mid-extraction]
    F --> G[Corrupted mix of v2.0.0 and v2.1.1 files]
    G --> H[Segmentation Fault: Exit Code 139]
```

---

## 🛠️ The Architecture Solutions

The updater has been redesigned to run reliably without interfering with other environments.

### 1. Targeted Process Termination (Scraping `/proc`)
Instead of a destructive global `pkill`, the script now uses standard Linux `/proc` filesystem inspection. It resolves the absolute target directory and kills only the processes launched from that exact folder:

```python
def kill_running_instances():
    import glob
    killed = 0
    for proc_dir in glob.glob('/proc/[0-9]*'):
        pid = os.path.basename(proc_dir)
        try:
            exe_link = os.path.join(proc_dir, 'exe')
            if os.path.exists(exe_link):
                exe_path = os.readlink(exe_link)
                # Only target binaries running inside this specific installation path
                if exe_path.startswith(INSTALL_DIR):
                    log(f"Stopping running process {pid} ({exe_path})...")
                    os.kill(int(pid), 9)
                    killed += 1
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            pass
```

### 2. Robust Download Integrity Verification
We now capture the `Content-Length` header returned from the server and compare it directly to the bytes written to the disk:

```python
# Check server expected size
expected_size = response.headers.get("Content-Length")
if expected_size:
    expected_size = int(expected_size)

# Verify size matches after download
if expected_size and os.path.exists(TEMP_TARBALL):
    actual_size = os.path.getsize(TEMP_TARBALL)
    if actual_size != expected_size:
        log(f"Download size mismatch! Expected {expected_size} bytes, got {actual_size} bytes.")
        os.remove(TEMP_TARBALL)
        return False
```

---

## 🚀 Execution & Verification

### Manual Repair Checklist
If an installation is already corrupted, it can be manually repaired using this process:
1. **Download the archive**:
   ```bash
   curl -L -o update.tar.gz "https://edgedl.me.gvt1.com/edgedl/release2/j0qc3/antigravity/stable/2.1.1-6123990880747520/linux-x64/Antigravity%20IDE.tar.gz"
   ```
2. **Extract with components stripped**:
   ```bash
   tar -xzf update.tar.gz --strip-components=1 -C "/home/jigyashu/Anti Gravity/Installation"
   ```
3. **Reset execution permissions**:
   ```bash
   chmod +x antigravity-ide bin/antigravity-ide chrome-sandbox chrome_crashpad_handler
   ```
4. **Launch the binary**:
   ```bash
   "/home/jigyashu/Anti Gravity/Installation/antigravity-ide"
   ```


---

## 🔒 Update Safety (v2)

The updater now also protects against the original failure mode end to end:

1. **Ignores `SIGHUP`**: closing the IDE (and the terminal the updater was started from) can no longer kill the updater mid-update.
2. **Verifies the archive** with `tar -tzf` before touching the install, which catches truncated downloads even without a `Content-Length` header.
3. **Extracts to a staging folder** next to the install, then swaps each entry in with fast renames. If anything fails part-way, the previous files are restored.
4. **Keeps repo files** (`.git`, `README.md`, `auto-update.py`, version file, `.desktop`) out of the swap.

Use a different install location with:

```bash
ANTIGRAVITY_INSTALL_DIR="$HOME/Apps/Antigravity" python3 auto-update.py
```
