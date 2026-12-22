# HTTP API

Run it with `docker compose up --build`. Interactive documentation is at `/docs`.

| Endpoint | Returns |
| --- | --- |
| `GET /v1/regions` | Codes, names and time zones |
| `GET /v1/outlook/{region}?site_mw=` | Tomorrow's instruction, hour by hour, with the hash of the ledger entry it came from |
| `POST /v1/simulate` | What a load of your choice would have experienced over the test years |
| `GET /healthz` | Liveness |
| `GET /metrics` | Prometheus metrics, including the age of the latest forecast |

A region's instruction is worked out for one pool of flexible load. A site asks with its own size and gets
its equal share, so many sites together stay inside the pool. A site larger than the pool is refused.

```sh
curl 'localhost:8000/v1/outlook/MISO?site_mw=200'
curl -X POST localhost:8000/v1/simulate -H 'content-type: application/json' \
     -d '{"region": "MISO", "load_mw": 2000}'
```

| Status | When |
| --- | --- |
| 404 | Unknown region, or a region left out of the latest forecast. The message says why |
| 422 | A size that is negative, zero, or larger than the pool |
| 503 | No forecast has been issued yet, or the latest one is for a day that is over |

There is no authentication: the service is read-only and everything it serves is public. Put it behind a gateway
before exposing it widely, because `/v1/simulate` does real work per request.
