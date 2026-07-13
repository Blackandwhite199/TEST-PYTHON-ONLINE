import os
import sys
import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from io import BytesIO
import base64

import cv2
import numpy as np
from openpyxl import Workbook
from qreader import QReader
import zxingcpp
from django.shortcuts import render
from django.http import HttpResponse, JsonResponse, FileResponse
from django.views.decorators.csrf import csrf_exempt
from django.conf import settings
from django.core.files.storage import default_storage
from django.core.files.base import ContentFile
from django.core.wsgi import get_wsgi_application
from django.urls import path
import json

# ---- Environment Setup ---- #
DEBUG = os.environ.get('DEBUG', 'False') == 'True'
RENDER_EXTERNAL_HOSTNAME = os.environ.get('RENDER_EXTERNAL_HOSTNAME', '')
SECRET_KEY = os.environ.get('SECRET_KEY', 'django-insecure-change-me-in-production')

ALLOWED_HOSTS = ['*']
if RENDER_EXTERNAL_HOSTNAME:
    ALLOWED_HOSTS = [RENDER_EXTERNAL_HOSTNAME, 'localhost', '127.0.0.1']

# ---- Django Configuration ---- #
if not settings.configured:
    settings.configure(
        DEBUG=DEBUG,
        SECRET_KEY=SECRET_KEY,
        ALLOWED_HOSTS=ALLOWED_HOSTS,
        ROOT_URLCONF=__name__,
        MIDDLEWARE=[
            'django.middleware.security.SecurityMiddleware',
            'django.middleware.common.CommonMiddleware',
            'django.middleware.csrf.CsrfViewMiddleware',
            'django.middleware.clickjacking.XFrameOptionsMiddleware',
        ],
        TEMPLATES=[{
            'BACKEND': 'django.template.backends.django.DjangoTemplates',
            'DIRS': [],
            'APP_NAME': 'app',
            'OPTIONS': {
                'context_processors': [
                    'django.template.context_processors.debug',
                    'django.template.context_processors.request',
                ],
            },
        }],
        INSTALLED_APPS=[
            'django.contrib.auth',
            'django.contrib.contenttypes',
            'django.contrib.sessions',
            'django.contrib.messages',
            'django.contrib.staticfiles',
        ],
        DATABASES={
            'default': {
                'ENGINE': 'django.db.backends.sqlite3',
                'NAME': os.path.join(os.path.dirname(__file__), 'db.sqlite3'),
            }
        },
        STATIC_URL='/static/',
        STATIC_ROOT=os.path.join(os.path.dirname(__file__), 'staticfiles'),
        MEDIA_URL='/media/',
        MEDIA_ROOT=os.path.join(os.path.dirname(__file__), 'media'),
        SESSION_ENGINE='django.contrib.sessions.backends.signed_cookies',
        USE_TZ=True,
        CSRF_TRUSTED_ORIGINS=['*'] if DEBUG else [f'https://{RENDER_EXTERNAL_HOSTNAME}'] if RENDER_EXTERNAL_HOSTNAME else [],
    )

# Initialize Django
import django
django.setup()

# ---- Constants ---- #
VALID_PREFIXES = ("24", "25", "26", "27", "28", "29")
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB

# ---- QR Reader ---- #
try:
    qreader = QReader()
except Exception as e:
    print(f"Warning: QReader initialization failed: {e}")
    qreader = None

# ---- Views ---- #

def home(request):
    """Home page - returns the main application"""
    return HttpResponse("""
    <!DOCTYPE html>
    <html>
    <head>
        <title>POD Rename Tool</title>
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            body { 
                font-family: Arial, sans-serif; 
                max-width: 800px; 
                margin: 50px auto; 
                padding: 20px;
                background: #eef2ff;
            }
            .container {
                background: white;
                padding: 40px;
                border-radius: 20px;
                box-shadow: 0 20px 60px rgba(79, 70, 229, 0.15);
                text-align: center;
            }
            h1 { color: #1e3a8a; }
            .btn {
                display: inline-block;
                padding: 12px 30px;
                background: #6366f1;
                color: white;
                text-decoration: none;
                border-radius: 10px;
                font-weight: 600;
                margin-top: 20px;
                transition: all 0.3s ease;
            }
            .btn:hover {
                background: #4f46e5;
                transform: translateY(-2px);
            }
        </style>
    </head>
    <body>
        <div class="container">
            <h1>📦 POD Rename Tool</h1>
            <p style="color: #6366f1; font-size: 1.2rem;">✨ Created by Akash 🚀</p>
            <p style="color: #4b5563;">Detect and organize your POD files</p>
            <a href="/app/" class="btn">Launch Application →</a>
            <p style="margin-top: 30px; color: #9ca3af; font-size: 0.9rem;">
                Upload images, scan for QR codes, and export organized files
            </p>
        </div>
    </body>
    </html>
    """, content_type='text/html')

def app_view(request):
    """Main application page with embedded HTML"""
    return HttpResponse(INDEX_HTML, content_type='text/html')

def health_check(request):
    """Health check endpoint for Render"""
    return JsonResponse({'status': 'healthy'})

@csrf_exempt
def scan_images(request):
    """Scan uploaded images for numbers"""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)
    
    files = request.FILES.getlist('images')
    if not files:
        return JsonResponse({'error': 'No images selected'}, status=400)
    
    # Validate file sizes
    for file in files:
        if file.size > MAX_FILE_SIZE:
            return JsonResponse({
                'error': f'File {file.name} exceeds maximum size of 50MB'
            }, status=413)
    
    results = []
    detected_total = 0
    not_detected_count = 0
    multi_detected_count = 0
    
    for file in files:
        try:
            # Read image
            img_bytes = file.read()
            nparr = np.frombuffer(img_bytes, np.uint8)
            img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            
            if img is None:
                results.append({
                    'filename': file.name,
                    'numbers': [],
                    'error': 'Could not load image'
                })
                not_detected_count += 1
                continue
            
            numbers = set()
            
            # QReader (QR codes)
            if qreader:
                try:
                    qr_results = qreader.detect_and_decode(image=img)
                    if qr_results:
                        for qr in qr_results:
                            matches = re.findall(r"\b\d{10}\b", qr)
                            for m in matches:
                                if m.startswith(VALID_PREFIXES):
                                    numbers.add(m)
                except Exception as e:
                    print(f"QReader error: {e}")
                    pass
            
            # ZXing (Barcode + QR fallback)
            try:
                zxing_results = zxingcpp.read_barcodes(img)
                for r in zxing_results:
                    text = r.text
                    matches = re.findall(r"\b\d{10}\b", text)
                    for m in matches:
                        if m.startswith(VALID_PREFIXES):
                            numbers.add(m)
            except Exception as e:
                print(f"ZXing error: {e}")
                pass
            
            numbers = list(numbers)
            results.append({
                'filename': file.name,
                'numbers': numbers,
                'error': None
            })
            
            detected_total += len(numbers)
            
            if len(numbers) == 0:
                not_detected_count += 1
            elif len(numbers) > 1:
                multi_detected_count += 1
                
        except Exception as e:
            results.append({
                'filename': file.name,
                'numbers': [],
                'error': str(e)
            })
            not_detected_count += 1
    
    # Store results in session for export
    request.session['scan_results'] = results
    
    return JsonResponse({
        'results': results,
        'summary': {
            'detected_total': detected_total,
            'not_detected_count': not_detected_count,
            'multi_detected_count': multi_detected_count,
            'total_scanned': len(files)
        }
    })

@csrf_exempt
def export_results(request):
    """Export results and organize files"""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)
    
    try:
        results = request.session.get('scan_results', [])
        if not results:
            return JsonResponse({'error': 'No results to export'}, status=400)
        
        # Get the original files from the request
        files = request.FILES.getlist('images')
        files_dict = {f.name: f for f in files}
        
        # Create export folder
        date_folder = f"POD_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}"
        base_dir = os.path.join(settings.MEDIA_ROOT, 'exports', date_folder)
        os.makedirs(base_dir, exist_ok=True)
        
        det_dir = os.path.join(base_dir, 'detected')
        multi_dir = os.path.join(base_dir, 'multi_detected')
        notdet_dir = os.path.join(base_dir, 'not_detected')
        
        os.makedirs(det_dir, exist_ok=True)
        os.makedirs(multi_dir, exist_ok=True)
        os.makedirs(notdet_dir, exist_ok=True)
        
        # Create Excel file
        wb = Workbook()
        ws = wb.active
        ws.append(["Original Filename", "Detected Number(s)"])
        
        for result in results:
            filename = result['filename']
            numbers = result['numbers']
            
            # Get file content from request
            file_obj = files_dict.get(filename)
            if not file_obj:
                continue
            
            ext = os.path.splitext(filename)[1]
            
            if len(numbers) == 1:
                new_name = f"{numbers[0]}{ext}"
                save_path = os.path.join(det_dir, new_name)
                file_obj.seek(0)
                with open(save_path, 'wb') as f:
                    f.write(file_obj.read())
                ws.append([filename, numbers[0]])
            elif len(numbers) > 1:
                for n in numbers:
                    new_name = f"{n}{ext}"
                    save_path = os.path.join(multi_dir, new_name)
                    file_obj.seek(0)
                    with open(save_path, 'wb') as f:
                        f.write(file_obj.read())
                ws.append([filename, ", ".join(numbers)])
            else:
                save_path = os.path.join(notdet_dir, filename)
                file_obj.seek(0)
                with open(save_path, 'wb') as f:
                    f.write(file_obj.read())
                ws.append([filename, ""])
        
        # Save Excel file
        excel_path = os.path.join(base_dir, 'detected_numbers.xlsx')
        wb.save(excel_path)
        
        # Create ZIP file
        zip_buffer = BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            for folder in ['detected', 'multi_detected', 'not_detected']:
                folder_path = os.path.join(base_dir, folder)
                if os.path.exists(folder_path):
                    for root, dirs, files_in_dir in os.walk(folder_path):
                        for file in files_in_dir:
                            file_path = os.path.join(root, file)
                            arcname = os.path.join(folder, file)
                            zip_file.write(file_path, arcname)
            zip_file.write(excel_path, 'detected_numbers.xlsx')
        
        zip_buffer.seek(0)
        
        # Clean up temp files
        shutil.rmtree(base_dir)
        
        response = FileResponse(
            zip_buffer,
            as_attachment=True,
            filename=f'{date_folder}.zip',
            content_type='application/zip'
        )
        
        return response
        
    except Exception as e:
        return JsonResponse({'error': f'Export failed: {str(e)}'}, status=500)

# ---- HTML Template ---- #

INDEX_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>POD Rename Tool</title>
    <style>
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }
        
        body {
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            background: #eef2ff;
            min-height: 100vh;
            display: flex;
            justify-content: center;
            align-items: center;
            padding: 20px;
        }
        
        .container {
            background: white;
            border-radius: 20px;
            padding: 40px;
            max-width: 1100px;
            width: 100%;
            box-shadow: 0 20px 60px rgba(79, 70, 229, 0.15);
        }
        
        h1 {
            color: #1e3a8a;
            font-size: 2.2rem;
            font-weight: 700;
            text-align: center;
            margin-bottom: 10px;
        }
        
        .subtitle {
            text-align: center;
            color: #6366f1;
            margin-bottom: 30px;
            font-weight: 500;
        }
        
        .stats-grid {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 20px;
            background: #6366f1;
            padding: 25px;
            border-radius: 15px;
            margin-bottom: 25px;
        }
        
        .stat-card {
            text-align: center;
            color: white;
        }
        
        .stat-label {
            font-size: 0.9rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.5px;
            opacity: 0.9;
            margin-bottom: 5px;
        }
        
        .stat-value {
            font-size: 2.8rem;
            font-weight: 700;
        }
        
        .stat-value.detected { color: #facc15; }
        .stat-value.not-detected { color: #ef4444; }
        .stat-value.multi { color: #f59e0b; }
        
        .btn-group {
            display: flex;
            gap: 15px;
            flex-wrap: wrap;
            justify-content: center;
            margin-bottom: 25px;
        }
        
        .btn {
            padding: 12px 30px;
            border: none;
            border-radius: 10px;
            font-weight: 600;
            font-size: 1rem;
            cursor: pointer;
            transition: all 0.3s ease;
            color: white;
        }
        
        .btn-primary {
            background: #22c55e;
        }
        
        .btn-primary:hover {
            background: #16a34a;
            transform: translateY(-2px);
            box-shadow: 0 5px 20px rgba(34, 197, 94, 0.3);
        }
        
        .btn-scan {
            background: #0ea5e9;
        }
        
        .btn-scan:hover {
            background: #0284c7;
            transform: translateY(-2px);
            box-shadow: 0 5px 20px rgba(14, 165, 233, 0.3);
        }
        
        .btn-export {
            background: #f97316;
        }
        
        .btn-export:hover {
            background: #ea580c;
            transform: translateY(-2px);
            box-shadow: 0 5px 20px rgba(249, 115, 22, 0.3);
        }
        
        .btn-danger {
            background: #dc2626;
        }
        
        .btn-danger:hover {
            background: #b91c1c;
            transform: translateY(-2px);
            box-shadow: 0 5px 20px rgba(220, 38, 38, 0.3);
        }
        
        .btn:disabled {
            opacity: 0.5;
            cursor: not-allowed;
            transform: none !important;
        }
        
        .file-input-wrapper {
            position: relative;
            overflow: hidden;
            display: inline-block;
        }
        
        .file-input-wrapper input[type=file] {
            position: absolute;
            left: 0;
            top: 0;
            opacity: 0;
            width: 100%;
            height: 100%;
            cursor: pointer;
        }
        
        .log-box {
            background: #1e1e2e;
            color: #cdd6f4;
            padding: 20px;
            border-radius: 12px;
            font-family: 'Consolas', monospace;
            font-size: 0.9rem;
            max-height: 350px;
            overflow-y: auto;
            margin: 20px 0 15px 0;
            line-height: 1.6;
        }
        
        .log-box::-webkit-scrollbar {
            width: 8px;
        }
        
        .log-box::-webkit-scrollbar-track {
            background: #313244;
            border-radius: 4px;
        }
        
        .log-box::-webkit-scrollbar-thumb {
            background: #89b4fa;
            border-radius: 4px;
        }
        
        .log-entry {
            padding: 2px 0;
        }
        
        .log-success { color: #a6e3a1; }
        .log-error { color: #f38ba8; }
        .log-warning { color: #f9e2af; }
        .log-info { color: #89b4fa; }
        
        .footer {
            text-align: center;
            color: #4f46e5;
            font-weight: 600;
            margin-top: 10px;
            font-size: 0.9rem;
        }
        
        #file-count {
            text-align: center;
            color: #4b5563;
            font-weight: 500;
            margin: 10px 0;
        }
        
        .progress {
            display: none;
            width: 100%;
            height: 4px;
            background: #e5e7eb;
            border-radius: 2px;
            overflow: hidden;
            margin: 15px 0;
        }
        
        .progress.active {
            display: block;
        }
        
        .progress-bar {
            height: 100%;
            background: linear-gradient(90deg, #6366f1, #8b5cf6);
            width: 0%;
            transition: width 0.3s ease;
            border-radius: 2px;
        }
        
        @media (max-width: 768px) {
            .container {
                padding: 20px;
            }
            
            .stats-grid {
                grid-template-columns: 1fr;
                gap: 15px;
            }
            
            .btn-group {
                flex-direction: column;
            }
            
            .btn {
                width: 100%;
            }
        }
    </style>
</head>
<body>
    <div class="container">
        <h1>📦 POD Rename Tool</h1>
        <p class="subtitle">✨ Detect and organize your POD files</p>
        
        <!-- Stats -->
        <div class="stats-grid" id="stats-grid">
            <div class="stat-card">
                <div class="stat-label">Detected Numbers</div>
                <div class="stat-value detected" id="detected-total">0</div>
            </div>
            <div class="stat-card">
                <div class="stat-label">Not Detected</div>
                <div class="stat-value not-detected" id="not-detected">0</div>
            </div>
            <div class="stat-card">
                <div class="stat-label">Multi Detected</div>
                <div class="stat-value multi" id="multi-detected">0</div>
            </div>
        </div>
        
        <!-- Buttons -->
        <div class="btn-group">
            <div class="file-input-wrapper">
                <button class="btn btn-primary">📂 Select Images</button>
                <input type="file" id="file-input" multiple accept=".jpg,.jpeg,.png,.JPG,.JPEG,.PNG">
            </div>
            <button class="btn btn-scan" id="scan-btn" disabled>🔄 Scan Images</button>
            <button class="btn btn-danger" id="clear-btn">🧹 Clear</button>
            <button class="btn btn-export" id="export-btn" disabled>📤 Export</button>
        </div>
        
        <div id="file-count">No images selected</div>
        
        <!-- Progress -->
        <div class="progress" id="progress">
            <div class="progress-bar" id="progress-bar"></div>
        </div>
        
        <!-- Log -->
        <div class="log-box" id="log-box">
            <div class="log-entry log-info">📌 Welcome to POD Rename Tool</div>
            <div class="log-entry log-info">📂 Select images to begin</div>
        </div>
        
        <div class="footer">✨ Created by Akash 🚀</div>
    </div>
    
    <script>
        let selectedFiles = [];
        let scanResults = [];
        
        const fileInput = document.getElementById('file-input');
        const scanBtn = document.getElementById('scan-btn');
        const clearBtn = document.getElementById('clear-btn');
        const exportBtn = document.getElementById('export-btn');
        const logBox = document.getElementById('log-box');
        const fileCount = document.getElementById('file-count');
        const progress = document.getElementById('progress');
        const progressBar = document.getElementById('progress-bar');
        
        const detectedTotal = document.getElementById('detected-total');
        const notDetected = document.getElementById('not-detected');
        const multiDetected = document.getElementById('multi-detected');
        
        function log(message, type = 'info') {
            const entry = document.createElement('div');
            entry.className = `log-entry log-${type}`;
            entry.textContent = message;
            logBox.appendChild(entry);
            logBox.scrollTop = logBox.scrollHeight;
        }
        
        function updateStats(summary) {
            detectedTotal.textContent = summary.detected_total || 0;
            notDetected.textContent = summary.not_detected_count || 0;
            multiDetected.textContent = summary.multi_detected_count || 0;
        }
        
        function resetStats() {
            detectedTotal.textContent = '0';
            notDetected.textContent = '0';
            multiDetected.textContent = '0';
        }
        
        // File selection
        fileInput.addEventListener('change', function(e) {
            const files = Array.from(this.files);
            if (files.length === 0) return;
            
            selectedFiles = files;
            fileCount.textContent = `Selected ${files.length} image(s)`;
            scanBtn.disabled = false;
            exportBtn.disabled = true;
            resetStats();
            
            log(`📂 Selected ${files.length} images. Ready to scan...`, 'info');
            scanResults = [];
        });
        
        // Scan images
        scanBtn.addEventListener('click', async function() {
            if (selectedFiles.length === 0) {
                log('⚠️ Please select images first.', 'warning');
                return;
            }
            
            this.disabled = true;
            progress.classList.add('active');
            progressBar.style.width = '0%';
            
            const formData = new FormData();
            selectedFiles.forEach(file => formData.append('images', file));
            
            try {
                const response = await fetch('/scan/', {
                    method: 'POST',
                    body: formData
                });
                
                if (!response.ok) throw new Error('Scan failed');
                
                const data = await response.json();
                scanResults = data.results;
                updateStats(data.summary);
                
                log('═'.repeat(70), 'info');
                log('📊 SCAN COMPLETED!', 'info');
                log(`  Total detected numbers : ${data.summary.detected_total}`, 'info');
                log(`  Not detected images    : ${data.summary.not_detected_count}`, 'info');
                log(`  Multi detected images  : ${data.summary.multi_detected_count}`, 'info');
                log('═'.repeat(70), 'info');
                
                scanResults.forEach(result => {
                    if (result.error) {
                        log(`❌ ${result.filename} → ERROR: ${result.error}`, 'error');
                    } else if (result.numbers.length === 0) {
                        log(`⚠️ ${result.filename} → Not detected`, 'warning');
                    } else if (result.numbers.length === 1) {
                        log(`✅ ${result.filename} → ${result.numbers[0]}`, 'success');
                    } else {
                        log(`🔄 ${result.filename} → MULTI: ${result.numbers.join(', ')}`, 'warning');
                    }
                });
                
                exportBtn.disabled = false;
                
            } catch (error) {
                log(`❌ Error: ${error.message}`, 'error');
            } finally {
                this.disabled = false;
                progress.classList.remove('active');
                progressBar.style.width = '0%';
            }
        });
        
        // Export
        exportBtn.addEventListener('click', async function() {
            if (scanResults.length === 0) {
                log('⚠️ Please scan images first.', 'warning');
                return;
            }
            
            this.disabled = true;
            log('📤 Exporting files...', 'info');
            
            const formData = new FormData();
            selectedFiles.forEach(file => formData.append('images', file));
            
            try {
                const response = await fetch('/export/', {
                    method: 'POST',
                    body: formData
                });
                
                if (!response.ok) throw new Error('Export failed');
                
                const blob = await response.blob();
                const url = window.URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = response.headers.get('content-disposition').split('filename=')[1].replace(/"/g, '');
                document.body.appendChild(a);
                a.click();
                document.body.removeChild(a);
                window.URL.revokeObjectURL(url);
                
                log('✅ Export completed successfully!', 'success');
                
            } catch (error) {
                log(`❌ Export error: ${error.message}`, 'error');
            } finally {
                this.disabled = false;
            }
        });
        
        // Clear
        clearBtn.addEventListener('click', function() {
            selectedFiles = [];
            scanResults = [];
            fileInput.value = '';
            fileCount.textContent = 'No images selected';
            scanBtn.disabled = true;
            exportBtn.disabled = true;
            resetStats();
            logBox.innerHTML = '';
            log('🧹 All data cleared ✓', 'info');
            log('📌 Ready for new scan', 'info');
        });
        
        log('🚀 Application loaded successfully', 'info');
    </script>
</body>
</html>
"""

# ---- URL Patterns ---- #

urlpatterns = [
    path('', home, name='home'),
    path('app/', app_view, name='app'),
    path('scan/', scan_images, name='scan'),
    path('export/', export_results, name='export'),
    path('health/', health_check, name='health'),
]

# ---- WSGI Application ---- #

application = get_wsgi_application()

# ---- Server ---- #

if __name__ == '__main__':
    from django.core.management import execute_from_command_line
    
    port = os.environ.get('PORT', 8000)
    execute_from_command_line(['manage.py', 'runserver', f'0.0.0.0:{port}'])
