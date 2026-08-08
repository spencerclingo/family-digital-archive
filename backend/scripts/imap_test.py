import os
import imaplib
import traceback

HOST = os.getenv('GMAIL_IMAP_HOST', 'imap.gmail.com')
PORT = int(os.getenv('GMAIL_IMAP_PORT', '993'))
EMAIL = os.getenv('GMAIL_EMAIL')
PASSWORD = os.getenv('GMAIL_APP_PASSWORD')

print('HOST:', HOST)
print('PORT:', PORT)
print('EMAIL:', repr(EMAIL))
print('PASSWORD:', repr(PASSWORD))

try:
    m = imaplib.IMAP4_SSL(HOST, PORT)
    print('server welcome:', repr(m.welcome))
    try:
        resp = m.login(EMAIL, PASSWORD)
        print('login response:', resp)
    except Exception:
        print('login exception:')
        traceback.print_exc()
    finally:
        try:
            m.logout()
        except Exception:
            pass
except Exception:
    print('connection exception:')
    traceback.print_exc()
