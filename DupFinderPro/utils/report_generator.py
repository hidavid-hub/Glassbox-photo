import base64
import time
import html
from io import BytesIO
from PIL import Image
from utils.helpers import format_bytes

def _create_thumbnail(image_path, size=(64, 64)):
    try:
        with Image.open(image_path) as img:
            img.thumbnail(size)
            buffered = BytesIO()
            img.save(buffered, format="PNG")
            # --- THIS IS THE CORRECTED LINE ---
            return f"data:image/png;base64,{base64.b64encode(buffered.getvalue()).decode()}"
    except Exception:
        return None

def generate_enhanced_html_report(filepath, duplicates, total_wasted_space, scan_path):
    safe_scan_path = html.escape(scan_path)

    html_content = f"""
<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><title>Duplicate File Report</title>
<style> body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; margin: 0; background-color: #f0f2f5; color: #1c1e21; }} .container {{ max-width: 1200px; margin: 20px auto; padding: 20px; background-color: #fff; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.1); }} h1, h2 {{ color: #1a2533; border-bottom: 2px solid #eef2f7; padding-bottom: 10px; }} #filterInput {{ width: 100%; padding: 12px; margin: 20px 0; border: 1px solid #ddd; border-radius: 6px; box-sizing: border-box; font-size: 16px; }} table {{ border-collapse: collapse; width: 100%; }} th, td {{ border: 1px solid #ddd; padding: 12px; text-align: left; vertical-align: middle; }} th {{ background-color: #eef2f7; font-weight: 600; }} tr:nth-child(even) {{ background-color: #f9f9f9; }} code {{ background-color: #eef2f7; padding: 3px 6px; border-radius: 4px; font-family: "SF Mono", "Consolas", "Courier New", monospace; word-break: break-all; }} .summary {{ padding: 20px; border-radius: 8px; background-color: #eef2f7; margin-bottom: 20px; }} .summary p {{ margin: 5px 0; }} .thumbnail {{ width: 64px; height: 64px; object-fit: cover; border-radius: 4px; }} </style>
</head><body><div class="container">
<h1>Duplicate File Report</h1>
<div class="summary">
    <h2>Scan Summary</h2>
    <p><strong>Scanned Directory:</strong> <code>{safe_scan_path}</code></p>
    <p><strong>Generated on:</strong> {time.strftime('%Y-%m-%d %H:%M:%S')}</p>
    <p><strong>Total Duplicate Sets Found:</strong> {len(duplicates)}</p>
    <p><strong>Total Wasted Space:</strong> <strong style="color: #d9534f;">{format_bytes(total_wasted_space)}</strong></p>
</div>
<input type="text" id="filterInput" onkeyup="filterTable()" placeholder="Search for file paths...">
<table id="resultsTable"> <thead><tr><th>Set</th><th>Size</th><th>Paths & Thumbnails</th></tr></thead> <tbody>
"""
    for i, dup_set in enumerate(duplicates):
        paths_html = ""
        for j, meta in enumerate(dup_set['metas']):
            path = html.escape(meta['path'])
            similarity_text = f" (Similarity: {dup_set['similarity_scores'][j]}%)" if 'similarity_scores' in dup_set else ""
            thumbnail_html = ""
            if meta['path'].lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp')):
                if thumb_data := _create_thumbnail(meta['path']):
                    thumbnail_html = f'<img src="{thumb_data}" class="thumbnail" alt="preview" style="float:left; margin-right: 10px;">'
            paths_html += f'<div style="margin-bottom: 10px; overflow: hidden;">{thumbnail_html}<code>{path}{similarity_text}</code></div>'
        html_content += f"""<tr><td>{i+1}</td><td>{format_bytes(dup_set['size'])}</td><td>{paths_html}</td></tr>"""
    html_content += """
</tbody></table>
<script>
function filterTable() {
    var input, filter, table, tr, td, i, txtValue;
    input = document.getElementById("filterInput"); filter = input.value.toUpperCase();
    table = document.getElementById("resultsTable"); tr = table.getElementsByTagName("tr");
    for (i = 1; i < tr.length; i++) {
        td = tr[i].getElementsByTagName("td")[2];
        if (td) { txtValue = td.textContent || td.innerText; if (txtValue.toUpperCase().indexOf(filter) > -1) { tr[i].style.display = ""; } else { tr[i].style.display = "none"; } }
    }
}
</script>
</div></body></html>"""
    with open(filepath, 'w', encoding='utf-8') as f: f.write(html_content)