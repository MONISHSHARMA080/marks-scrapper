import subprocess
import json

proc = subprocess.Popen(
    [
        "agy",
        "--dangerously-skip-permissions",
        "--disable-slash-commands",
        "--model", "gemini-3.7-flash-low",
        "--effort", "low",
        "--input-format", "stream-json",
        "--output-format", "stream-json",
    ],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
    bufsize=1,
)

msg = {
    "event": "user",
    "message": {
        "content": [{"type": "text", "text": "What is the content of this image?"}],
        "media": [{"mime_type": "image/png", "uri": "file:///home/monish/code/marks-scraping/results/test.png"}]
    }
}
proc.stdin.write(json.dumps(msg) + "\n")
proc.stdin.flush()

for line in proc.stdout:
    print(line.strip())
