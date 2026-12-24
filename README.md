# PakkaPay: how to run
1. `python server.py` (Python 3.8+, no installs)
2. Stall screen: http://localhost:8000 (demo logins: 9000000001 / 1111 and 9000000002 / 2222, or register). Tap "Start voice".
3. Bank screen: http://localhost:8000/bank (bank key shown in terminal).
4. Tests: `python test_stall.py`

For a quick demo: `WINDOW_SECONDS=30 python server.py`
The QR needs internet once to load its library. The bank is simulated; real use needs a payment gateway and HTTPS.
