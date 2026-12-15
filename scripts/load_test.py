import concurrent.futures, json, time, urllib.request, urllib.error
URL = "http://localhost:8080/api/chat"
def one(i):
    body = json.dumps({"message": "2026년 남해 SST 월평균 분석해줘", "tenant": "agency"}).encode()
    req = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, time.time() - t
    except urllib.error.HTTPError as e:
        return e.code, time.time() - t  # 429 = quota working as designed
if __name__ == "__main__":
    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as ex:
        results = list(ex.map(one, range(200)))
    lat = sorted(x[1] for x in results)
    print(f"n={len(results)} ok={sum(s==200 for s,_ in results)} p50={lat[len(lat)//2]:.3f}s p95={lat[int(len(lat)*.95)]:.3f}s")
