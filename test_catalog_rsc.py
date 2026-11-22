import requests

url = "https://rmrl.in/en/dl/books?page=4"
req_headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "RSC": "1",
    "Next-Router-State-Tree": "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22books%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D"
}

resp = requests.get(url, headers=req_headers, timeout=20)
text = resp.text

pos = 0
while True:
    idx = text.find("Id_book", pos)
    if idx == -1:
        break
    snippet = text[max(0, idx-50):min(len(text), idx+150)]
    print(f"--- AT POSITION {idx} ---")
    print(repr(snippet))
    pos = idx + 100
    if pos > idx + 500:
        break
