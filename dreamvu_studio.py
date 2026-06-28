from flask import Flask, Response, request, render_template_string, stream_with_context, session, redirect, url_for, flash
import boto3
from botocore.client import Config
import subprocess
import numpy as np
import cv2
import os
from functools import wraps

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "change_this_to_random_string_for_security")

# --- ⚙️ ENDPOINT CONFIGURATION ---
# Define the available endpoints for the user to choose from
ENDPOINTS = {
    "public": "https://s3.jp-tok.cloud-object-storage.appdomain.cloud",        # Access from Home/Office
    "private": "https://s3.private.jp-tok.cloud-object-storage.appdomain.cloud", # Access from inside IBM Cloud
    "direct": "https://s3.direct.jp-tok.cloud-object-storage.appdomain.cloud"    # Access from IBM Bare Metal/VPC
}

# Buckets (ID : Display Label)
BUCKETS = {
    "bucket-ipod6qb31z9t9pa": "Bucket A (Raw Captures)",
    "bucket-3f32pcrtuf65h3h-processed-raw": "Bucket B (Processed)"
}


# --- 🛠️ UTILITIES ---
def get_s3_client(access_key, secret_key, endpoint_url):
    """Creates an S3 client using provided credentials and endpoint"""
    return boto3.client(
        's3', endpoint_url=endpoint_url,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=Config(signature_version='s3v4', s3={'addressing_style': 'path'})
    )

def get_session_s3():
    """Helper to get S3 client using logged-in session credentials"""
    if 'access_key' not in session or 'secret_key' not in session or 'endpoint' not in session:
        return None
    return get_s3_client(session['access_key'], session['secret_key'], session['endpoint'])

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'access_key' not in session:
            return redirect(url_for('login', next=request.url))
        return f(*args, **kwargs)
    return decorated_function

def decode_yuv_to_jpeg(yuv_bytes, width=1920, height=1080):
    try:
        frame_size = width * height * 3 // 2
        if len(yuv_bytes) < frame_size: return None
        yuv_data = np.frombuffer(yuv_bytes[:frame_size], dtype=np.uint8)
        yuv_data = yuv_data.reshape((int(height * 1.5), width))
        bgr = cv2.cvtColor(yuv_data, cv2.COLOR_YUV2RGB_NV12)
        _, jpeg = cv2.imencode('.jpg', bgr)
        return jpeg.tobytes()
    except: return None

# --- 🎥 TRANSCODING ENGINE ---
def transcode_stream(s3_url):
    # FFmpeg command for Universal Playback (H.264/AAC)
    cmd = [
        'ffmpeg', '-re', '-i', s3_url,
        '-c:v', 'libx264', '-preset', 'ultrafast', '-tune', 'zerolatency',
        '-c:a', 'aac', '-ar', '44100', '-ac', '2',
        '-f', 'ismv', '-'
    ]
    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while True:
            data = process.stdout.read(4096)
            if not data: break
            yield data
    finally:
        process.kill()

# --- 🚀 ROUTES ---

@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        ak = request.form.get('access_key').strip()
        sk = request.form.get('secret_key').strip()
        network_type = request.form.get('network_type') # 'public', 'private', or 'direct'

        selected_endpoint = ENDPOINTS.get(network_type, ENDPOINTS['public'])

        # 1. Test the credentials immediately
        try:
            test_client = get_s3_client(ak, sk, selected_endpoint)
            # Try a lightweight operation to verify keys
            test_client.list_buckets()

            # 2. If successful, save to session
            session['access_key'] = ak
            session['secret_key'] = sk
            session['endpoint'] = selected_endpoint
            session['network_label'] = network_type.upper() # Just for display

            return redirect(request.args.get('next') or url_for('index'))

        except Exception as e:
            error = f"Connection Failed: {str(e)}"

    return f"""
    <body style='font-family:sans-serif; display:flex; justify-content:center; align-items:center; height:100vh; background:#f4f4f9;'>
        <form method='post' style='padding:40px; background:white; border-radius:8px; box-shadow:0 10px 25px rgba(0,0,0,0.1); width: 350px;'>
            <h2 style='margin-top:0; text-align:center;'>🔑 DreamVu Login</h2>

            {f"<div style='background:#f8d7da; color:#721c24; padding:10px; border-radius:4px; font-size:12px; margin-bottom:15px;'>{error}</div>" if error else ""}

            <label style='font-size:12px; font-weight:bold;'>Connection Type</label>
            <select name="network_type" style='padding:10px; width:100%; margin-bottom:15px; box-sizing:border-box; border:1px solid #ccc; border-radius:4px; background:white;'>
                <option value="public">Public Internet (Home/Office)</option>
                <option value="private">IBM Private Cloud (Internal)</option>
                <option value="direct">IBM Direct Link</option>
            </select>

            <label style='font-size:12px; font-weight:bold;'>Access Key ID</label>
            <input type='text' name='access_key' required style='padding:10px; width:100%; margin-bottom:15px; box-sizing:border-box; border:1px solid #ccc; border-radius:4px;'>

            <label style='font-size:12px; font-weight:bold;'>Secret Access Key</label>
            <input type='password' name='secret_key' required style='padding:10px; width:100%; margin-bottom:20px; box-sizing:border-box; border:1px solid #ccc; border-radius:4px;'>

            <button type='submit' style='padding:12px; width:100%; background:#007bff; color:white; border:none; border-radius:4px; cursor:pointer; font-weight:bold;'>Connect</button>
        </form>
    </body>
    """

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/')
@login_required
def index():
    bucket_id = request.args.get('bucket', list(BUCKETS.keys())[0])
    prefix = request.args.get('path', "")
    s3 = get_session_s3()

    # Path Handling
    search_prefix = prefix
    if search_prefix and not search_prefix.endswith('/'): search_prefix += '/'

    # Breadcrumbs
    breadcrumbs = []
    parts = [p for p in prefix.strip('/').split('/') if p]
    accumulated = ""
    for part in parts:
        accumulated += part + "/"
        breadcrumbs.append({'name': part, 'path': accumulated})

    # Fetch Data
    folders, files = [], []
    unique_extensions = set()

    try:
        resp = s3.list_objects_v2(Bucket=bucket_id, Prefix=search_prefix, Delimiter='/')
        folders = [p['Prefix'] for p in resp.get('CommonPrefixes', [])]
        raw_files = resp.get('Contents', [])

        for f in raw_files:
            size_mb = f['Size'] / 1024 / 1024
            ext = f['Key'].split('.')[-1].lower() if '.' in f['Key'] else 'unknown'
            unique_extensions.add(ext)

            # Categorize
            category = "other"
            if ext in ['mp4', 'mov', 'mkv', 'avi']: category = "video"
            elif ext in ['jpg', 'png', 'jpeg', 'bmp', 'gif', 'webp']: category = "image"
            elif ext in ['txt', 'log', 'json', 'csv', 'xml', 'py', 'md']: category = "text"
            elif ext == 'yuv': category = "raw"

            files.append({
                'key': f['Key'],
                'name': f['Key'].split('/')[-1],
                'size': f"{size_mb:.2f} MB",
                'bytes': f['Size'],
                'last_mod': f['LastModified'].strftime("%Y-%m-%d %H:%M:%S"),
                'etag': f.get('ETag', '').replace('"', ''),
                'storage': f.get('StorageClass', 'STANDARD'),
                'ext': ext,
                'category': category
            })

    except Exception as e:
        print(f"S3 Error: {e}")
        # If credentials expired or invalid, force logout
        if "Forbidden" in str(e) or "InvalidAccessKeyId" in str(e):
            session.clear()
            return redirect(url_for('login'))

    sorted_exts = sorted(list(unique_extensions))

    return render_template_string(HTML_TEMPLATE,
                                  buckets=BUCKETS, active_bucket=bucket_id,
                                  current_path=prefix, breadcrumbs=breadcrumbs,
                                  folders=folders, files=files,
                                  extensions=sorted_exts,
                                  network_mode=session.get('network_label', 'UNKNOWN'))

@app.route('/stream')
@login_required
def stream_video():
    bucket = request.args.get('bucket')
    key = request.args.get('key')
    s3 = get_session_s3()
    try:
        source_url = s3.generate_presigned_url('get_object', Params={'Bucket': bucket, 'Key': key}, ExpiresIn=300)
        return Response(stream_with_context(transcode_stream(source_url)), mimetype='video/mp4')
    except Exception:
        return "Error generating stream", 500

@app.route('/preview_text')
@login_required
def preview_text():
    bucket = request.args.get('bucket')
    key = request.args.get('key')
    s3 = get_session_s3()
    try:
        data = s3.get_object(Bucket=bucket, Key=key, Range='bytes=0-5000')['Body'].read().decode('utf-8', errors='replace')
        return data
    except: return "Error reading file."

@app.route('/decode_yuv')
@login_required
def decode_yuv():
    bucket = request.args.get('bucket')
    key = request.args.get('key')
    s3 = get_session_s3()
    try:
        data = s3.get_object(Bucket=bucket, Key=key, Range='bytes=0-3110400')['Body'].read()
        jpeg_bytes = decode_yuv_to_jpeg(data)
        if jpeg_bytes:
            return Response(jpeg_bytes, mimetype='image/jpeg')
        return "Decoding Failed", 400
    except: return "Error", 500

@app.route('/download')
@login_required
def download_file():
    bucket = request.args.get('bucket')
    key = request.args.get('key')
    s3 = get_session_s3()
    url = s3.generate_presigned_url('get_object', Params={'Bucket': bucket, 'Key': key}, ExpiresIn=3600)
    return redirect(url)

@app.route('/view_image')
@login_required
def view_image():
    bucket = request.args.get('bucket')
    key = request.args.get('key')
    s3 = get_session_s3()
    url = s3.generate_presigned_url('get_object', Params={'Bucket': bucket, 'Key': key}, ExpiresIn=300)
    return redirect(url)

# --- 🎨 FRONTEND ---
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>DreamVu Studio</title>
    <link href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.0.0/css/all.min.css" rel="stylesheet">
    <style>
        :root { --sidebar-w: 350px; --primary: #007bff; --bg: #f8f9fa; --border: #dee2e6; }
        body { margin: 0; font-family: 'Segoe UI', system-ui, sans-serif; height: 100vh; display: flex; overflow: hidden; background: var(--bg); }

        /* Layout */
        .sidebar { width: var(--sidebar-w); background: white; border-right: 1px solid var(--border); display: flex; flex-direction: column; z-index: 2; }
        .main { flex: 1; display: flex; flex-direction: column; overflow: hidden; position: relative; }

        /* Header */
        .header { height: 60px; background: white; border-bottom: 1px solid var(--border); display: flex; align-items: center; padding: 0 20px; justify-content: space-between; }
        .breadcrumb { display: flex; gap: 5px; font-size: 14px; color: #555; }
        .breadcrumb a { text-decoration: none; color: var(--primary); }
        .breadcrumb span { color: #999; }

        /* Sidebar Controls */
        .controls { padding: 15px; border-bottom: 1px solid var(--border); background: #fdfdfd; }
        select, input[type="text"] { width: 100%; padding: 8px; margin-bottom: 10px; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box; }

        /* Dynamic Filters */
        .filter-container { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; padding: 5px; border: 1px solid #eee; border-radius: 4px; max-height: 80px; overflow-y: auto; }
        .filter-item { font-size: 11px; display: flex; align-items: center; gap: 4px; color: #555; background: #eee; padding: 2px 6px; border-radius: 10px; cursor: pointer; }
        .filter-item:hover { background: #ddd; }

        /* File List */
        .file-list { flex: 1; overflow-y: auto; }
        .file-item { display: flex; padding: 10px 15px; border-bottom: 1px solid #f0f0f0; cursor: pointer; align-items: center; transition: background 0.2s; }
        .file-item:hover { background: #e9ecef; }
        .file-item.active { background: #e7f1ff; border-left: 3px solid var(--primary); }
        .file-icon { width: 25px; text-align: center; margin-right: 10px; color: #666; }
        .file-info { flex: 1; overflow: hidden; }
        .file-name { font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; display: block; }
        .file-meta { font-size: 11px; color: #999; }

        /* Preview Area */
        .preview-pane { flex: 1; padding: 30px; overflow-y: auto; display: flex; justify-content: center; align-items: flex-start; }
        .preview-card { background: white; border-radius: 8px; box-shadow: 0 4px 15px rgba(0,0,0,0.05); width: 100%; max-width: 900px; padding: 20px; }
        .card-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; border-bottom: 1px solid #eee; padding-bottom: 15px; }

        /* Metadata Table */
        .meta-table { width: 100%; border-collapse: collapse; margin-top: 20px; font-size: 13px; }
        .meta-table td { padding: 6px; border-bottom: 1px solid #eee; }
        .meta-label { color: #666; font-weight: 600; width: 120px; }

        /* Content Types */
        video { width: 100%; background: black; border-radius: 4px; }
        img { max-width: 100%; height: auto; border-radius: 4px; }
        pre { background: #f4f4f4; padding: 15px; border-radius: 4px; overflow: auto; max-height: 500px; font-size: 12px; }

        .btn { padding: 6px 12px; border-radius: 4px; text-decoration: none; font-size: 13px; display: inline-block; cursor: pointer; }
        .btn-primary { background: var(--primary); color: white; border: none; }
        .btn-outline { border: 1px solid #ccc; color: #333; background: white; }
    </style>
</head>
<body>

    <div class="sidebar">
        <div style="padding: 15px; background: #2c3e50; color: white; display: flex; justify-content: space-between; align-items: center;">
            <div style="font-weight: bold; font-size: 16px;"><i class="fas fa-video"></i> DreamVu Studio</div>
            <a href="/logout" style="color: #aaa; text-decoration: none; font-size: 12px;"><i class="fas fa-sign-out-alt"></i></a>
        </div>

        <div class="controls">
            <div style="font-size: 10px; color: #999; margin-bottom: 10px; text-transform: uppercase; font-weight: bold;">
                MODE: {{ network_mode }}
            </div>

            <form id="bucketForm" method="get">
                <select name="bucket" onchange="document.getElementById('bucketForm').submit()">
                    {% for id, label in buckets.items() %}
                        <option value="{{ id }}" {% if id == active_bucket %}selected{% endif %}>{{ label }}</option>
                    {% endfor %}
                </select>
                <input type="hidden" name="path" value="">
            </form>

            <div style="font-size: 12px; margin-bottom: 5px; font-weight: bold; color: #555;">Filter Types:</div>
            <div class="filter-container">
                {% for ext in extensions %}
                    <label class="filter-item">
                        <input type="checkbox" class="file-filter" value="{{ ext }}" checked onchange="filterFiles()"> .{{ ext }}
                    </label>
                {% else %}
                    <span style="color:#999; font-size:11px;">No files in folder</span>
                {% endfor %}
            </div>

            <input type="text" id="searchInput" placeholder="🔎 Search Name..." onkeyup="filterFiles()">

            <select id="sortSelect" onchange="sortFiles()">
                <option value="name">Sort by Name (A-Z)</option>
                <option value="newest">Sort by Newest</option>
                <option value="size">Sort by Size</option>
            </select>
        </div>

        <div class="file-list" id="fileList">
            {% if current_path %}
                {% set parent = current_path.rstrip('/').split('/')[:-1]|join('/') %}
                {% if parent %}{% set parent = parent + '/' %}{% endif %}
                <div class="file-item" onclick="location.href='/?bucket={{ active_bucket }}&path={{ parent }}'">
                    <div class="file-icon"><i class="fas fa-level-up-alt"></i></div>
                    <div class="file-info"><span class="file-name">.. (Back)</span></div>
                </div>
            {% endif %}

            {% for folder in folders %}
                <div class="file-item" onclick="location.href='/?bucket={{ active_bucket }}&path={{ folder }}'">
                    <div class="file-icon" style="color: #f39c12;"><i class="fas fa-folder"></i></div>
                    <div class="file-info"><span class="file-name">{{ folder.split('/')[-2] }}</span></div>
                </div>
            {% endfor %}

            {% for f in files %}
                <div class="file-item file-entry"
                     data-name="{{ f.name }}"
                     data-date="{{ f.last_mod }}"
                     data-size="{{ f.bytes }}"
                     data-ext="{{ f.ext }}"
                     onclick='loadPreview({{ f|tojson }})'>
                    <div class="file-icon">
                        {% if f.category == 'video' %}<i class="fas fa-film"></i>
                        {% elif f.category == 'image' %}<i class="fas fa-image"></i>
                        {% elif f.category == 'raw' %}<i class="fas fa-microchip"></i>
                        {% else %}<i class="far fa-file"></i>{% endif %}
                    </div>
                    <div class="file-info">
                        <span class="file-name">{{ f.name }}</span>
                        <span class="file-meta">{{ f.size }} • {{ f.ext|upper }}</span>
                    </div>
                </div>
            {% endfor %}
        </div>
    </div>

    <div class="main">
        <div class="header">
            <div class="breadcrumb">
                <a href="/?bucket={{ active_bucket }}"><i class="fas fa-home"></i> Root</a>
                {% for b in breadcrumbs %}
                    <span>/</span>
                    <a href="/?bucket={{ active_bucket }}&path={{ b.path }}">{{ b.name }}</a>
                {% endfor %}
            </div>
        </div>

        <div class="preview-pane">
            <div id="emptyState" style="text-align: center; color: #999; margin-top: 50px;">
                <i class="fas fa-photo-video" style="font-size: 60px; margin-bottom: 20px;"></i>
                <h2>Select a file to preview</h2>
            </div>

            <div id="previewCard" class="preview-card" style="display: none;">
                <div class="card-header">
                    <div>
                        <h3 id="previewTitle" style="margin: 0;">Filename.mp4</h3>
                        <span id="previewMeta" style="font-size: 12px; color: #666;">24 MB</span>
                    </div>
                    <a id="downloadBtn" href="#" class="btn btn-outline"><i class="fas fa-download"></i> Original</a>
                </div>

                <div id="contentArea"></div>

                <h4 style="margin-bottom: 5px; margin-top: 30px; border-bottom: 1px solid #eee; padding-bottom: 5px;">ℹ️ Metadata</h4>
                <table class="meta-table">
                    <tr><td class="meta-label">File Key</td><td id="metaKey"></td></tr>
                    <tr><td class="meta-label">Size</td><td id="metaSize"></td></tr>
                    <tr><td class="meta-label">Last Modified</td><td id="metaDate"></td></tr>
                    <tr><td class="meta-label">Extension</td><td id="metaType"></td></tr>
                    <tr><td class="meta-label">Storage</td><td id="metaStorage"></td></tr>
                    <tr><td class="meta-label">ETag</td><td id="metaEtag"></td></tr>
                </table>
            </div>
        </div>
    </div>

    <script>
        const bucket = "{{ active_bucket }}";

        function loadPreview(file) {
            document.getElementById('emptyState').style.display = 'none';
            document.getElementById('previewCard').style.display = 'block';

            // Header Info
            document.getElementById('previewTitle').innerText = file.name;
            document.getElementById('previewMeta').innerText = file.size;
            document.getElementById('downloadBtn').href = `/download?bucket=${bucket}&key=` + encodeURIComponent(file.key);

            // Populate Metadata Table
            document.getElementById('metaKey').innerText = file.key;
            document.getElementById('metaSize').innerText = file.size + " (" + file.bytes + " bytes)";
            document.getElementById('metaDate').innerText = file.last_mod;
            document.getElementById('metaType').innerText = "." + file.ext;
            document.getElementById('metaStorage').innerText = file.storage;
            document.getElementById('metaEtag').innerText = file.etag;

            const container = document.getElementById('contentArea');
            container.innerHTML = '<div style="text-align:center"><i class="fas fa-spinner fa-spin"></i> Loading...</div>';

            const ext = file.ext;
            const key = encodeURIComponent(file.key);

            // [UPDATED] Added gif, webp, and avi support
            if (['mp4', 'mov', 'mkv', 'avi'].includes(ext)) {
                container.innerHTML = `
                    <video controls autoplay>
                        <source src="/stream?bucket=${bucket}&key=${key}" type="video/mp4">
                        Your browser does not support video.
                    </video>
                    <div style="margin-top:10px; font-size:12px; color:green;">
                        <i class="fas fa-check-circle"></i> Live Transcoding Active
                    </div>`;
            } else if (['jpg', 'png', 'jpeg', 'bmp', 'gif', 'webp'].includes(ext)) {
                container.innerHTML = `<img src="/view_image?bucket=${bucket}&key=${key}">`;
            } else if (ext === 'yuv') {
                container.innerHTML = `
                    <div style="text-align:center">
                        <img src="/decode_yuv?bucket=${bucket}&key=${key}" style="border: 2px solid red;">
                        <p style="color:red; font-size:12px;">⚠️ Decoded Raw YUV Frame</p>
                    </div>`;
            } else if (['txt', 'log', 'json', 'csv', 'xml', 'py', 'md'].includes(ext)) {
                fetch(`/preview_text?bucket=${bucket}&key=${key}`)
                    .then(res => res.text())
                    .then(text => {
                        container.innerHTML = `<pre>${text}</pre>`;
                    });
            } else {
                container.innerHTML = `<div style="padding:40px; text-align:center; color:#666;">No preview available for this file type.</div>`;
            }

            document.querySelectorAll('.file-item').forEach(el => el.classList.remove('active'));
            event.currentTarget.classList.add('active');
        }

        // --- Client Side Filter & Sort ---
        function filterFiles() {
            const term = document.getElementById('searchInput').value.toLowerCase();

            // Get all checked extensions
            const checkboxes = document.querySelectorAll('.file-filter:checked');
            const checkedExts = Array.from(checkboxes).map(cb => cb.value);

            const items = document.querySelectorAll('.file-entry');
            items.forEach(item => {
                const name = item.getAttribute('data-name').toLowerCase();
                const ext = item.getAttribute('data-ext');

                // Show if name matches AND extension is checked
                if (name.includes(term) && checkedExts.includes(ext)) {
                    item.style.display = 'flex';
                } else {
                    item.style.display = 'none';
                }
            });
        }

        function sortFiles() {
            const type = document.getElementById('sortSelect').value;
            const list = document.getElementById('fileList');
            const items = Array.from(document.querySelectorAll('.file-entry'));

            items.sort((a, b) => {
                let valA, valB;
                if (type === 'name') {
                    valA = a.getAttribute('data-name').toLowerCase();
                    valB = b.getAttribute('data-name').toLowerCase();
                    return valA.localeCompare(valB);
                } else if (type === 'newest') {
                    valA = new Date(a.getAttribute('data-date'));
                    valB = new Date(b.getAttribute('data-date'));
                    return valB - valA;
                } else if (type === 'size') {
                    valA = parseFloat(a.getAttribute('data-size'));
                    valB = parseFloat(b.getAttribute('data-size'));
                    return valB - valA;
                }
            });

            items.forEach(item => list.appendChild(item));
        }
    </script>
</body>
</html>
"""

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, threaded=True)
