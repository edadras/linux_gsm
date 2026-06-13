# gsm_sms

ارسال و دریافت **پیامک (SMS)** در لینوکس از طریق یک **مودم GSM** یا **گوشی موبایل** که با USB وصل شده است — به‌صورت کد پایتون.

> Send and receive SMS on Linux through a USB-connected GSM modem or mobile phone, from Python code.

این کتابخانه با **AT command** روی پورت سریال کار می‌کند و برای بدنه‌ی پیام از **حالت PDU** استفاده می‌کند.

**امکانات:**
- ✅ متن **فارسی/عربی و اموجی** (یونیکد UCS2) و انگلیسی (GSM-7)
- ✅ **پیام‌های طولانی**: ارسال خودکار به‌صورت چندتکه‌ای (concatenated/UDH) و سرِ هم کردن خودکار در دریافت
- ✅ **باز کردن قفل سیم با PIN** (`AT+CPIN`)
- ✅ **دریافت بلادرنگ** با اعلان `+CMTI` (به‌علاوه‌ی polling به‌عنوان پشتیبان)
- ✅ خواندن/تنظیم شماره‌ی مرکز پیام **SMSC** و نمایش اطلاعات مودم (سازنده/مدل/IMEI)
- ✅ **USSD** (مثل `*123#` برای مانده/شارژ)
- ✅ **گزارش تحویل (delivery report)**: درخواست هنگام ارسال و خواندن وضعیت تحویل

---

## ۱) سخت‌افزار سازگار

- دانگل‌های USB GSM: مثل Huawei (E173/E303/E3531)، ZTE
- ماژول‌ها: SIMCom **SIM800/SIM900/SIM7600**، Quectel و مشابه
- گوشی موبایل: اگر گوشی حالت **modem/PPP** یا «USB tethering با interface مودم» را پشتیبانی کند، روی `/dev/ttyACM0` ظاهر می‌شود. (خیلی از گوشی‌های اندرویدی جدید این حالت AT را به‌صورت پیش‌فرض نمی‌دهند؛ یک دانگل GSM ساده مطمئن‌ترین گزینه است.)

سیم‌کارت باید داخل مودم باشد و **PIN آن غیرفعال** باشد (یا با AT+CPIN وارد شود).

---

## ۲) پیدا کردن پورت در لینوکس

بعد از اتصال USB:

```bash
ls /dev/ttyUSB* /dev/ttyACM*
dmesg | grep -i tty     # برای دیدن اینکه چه پورتی اضافه شد
```

مودم‌های Huawei معمولاً چند پورت می‌سازند (`ttyUSB0`, `ttyUSB1`, ...). پورتی که جواب AT می‌دهد همان پورت کنترل است؛ معمولاً اولین یا دومی. با دستور `info` می‌توانید امتحان کنید.

### دسترسی بدون sudo

کاربر شما باید در گروه `dialout` باشد:

```bash
sudo usermod -aG dialout $USER
# سپس logout/login کنید تا اعمال شود
```

---

## ۳) نصب

```bash
git clone https://github.com/edadras/linux_gsm.git
cd linux_gsm
python3 -m venv .venv && source .venv/bin/activate
pip install -e .          # یا: pip install -r requirements.txt
```

---

## ۴) استفاده از خط فرمان (CLI)

```bash
# لیست پورت‌های موجود
python -m gsm_sms ports

# اطلاعات مودم/سیم/شبکه/سیگنال
python -m gsm_sms info --port /dev/ttyUSB0

# ارسال پیامک (فارسی و طولانی هم کار می‌کند)
python -m gsm_sms send --port /dev/ttyUSB0 --to +989120000000 --text "سلام دنیا"

# اگر سیم‌کارت PIN دارد:
python -m gsm_sms send --port /dev/ttyUSB0 --pin 1234 --to +98... --text "..."

# خواندن پیام‌های ذخیره‌شده
python -m gsm_sms list --port /dev/ttyUSB0

# گوش دادن بلادرنگ به پیام‌های جدید (تا Ctrl-C). با --keep پیام‌ها حذف نمی‌شوند.
python -m gsm_sms listen --port /dev/ttyUSB0

# اجرای کد USSD (مثلاً مانده/شارژ) — کد را با کوتیشن بدهید
python -m gsm_sms ussd --port /dev/ttyUSB0 --code '*123#'

# ارسال با درخواست گزارش تحویل، سپس دیدن گزارش‌ها
python -m gsm_sms send --port /dev/ttyUSB0 --to +98... --text "..." --report
python -m gsm_sms reports --port /dev/ttyUSB0
```

اگر `--port` را ندهید، اولین پورت سریال موجود به‌صورت خودکار انتخاب می‌شود. گزینه‌ی `-v` کل تبادل AT command را چاپ می‌کند (برای عیب‌یابی).

---

## ۵) استفاده در کد پایتون

### ارسال

```python
from gsm_sms import GsmModem

# pin اختیاری است؛ فقط اگر سیم‌کارت قفل باشد لازم است.
with GsmModem("/dev/ttyUSB0", pin="1234") as modem:
    modem.wait_for_network()                 # صبر تا ثبت در شبکه
    # پیام‌های طولانی به‌صورت خودکار چندتکه‌ای ارسال می‌شوند:
    modem.send_sms("+989120000000", "سلام! Hello 🌍 " * 20)
```

### دریافت (بلادرنگ)

```python
from gsm_sms import GsmModem

with GsmModem("/dev/ttyUSB0") as modem:
    def on_message(sms):
        print(sms.sender, sms.timestamp, sms.text)

    # listen با اعلان +CMTI بلادرنگ کار می‌کند و چندتکه‌ای‌ها را سرِ هم می‌کند.
    # پیام‌ها به‌صورت پیش‌فرض بعد از پردازش حذف می‌شوند (delete_after=False برای نگه‌داشتن).
    modem.listen(on_message)
```

### دریافت (یک‌بار / polling)

```python
from gsm_sms import GsmModem

with GsmModem("/dev/ttyUSB0") as modem:
    for sms in modem.read_all_sms():         # همه‌ی پیام‌ها (چندتکه‌ای سرِ هم شده)
        print(sms.all_indices, sms.status, sms.sender, sms.text)

    new = modem.wait_for_sms(poll_interval=5)  # صبر تا رسیدن پیام جدید
    for sms in new:
        print("جدید:", sms.sender, sms.text)
        modem.delete(sms)                    # حذف همه‌ی تکه‌های پیام (اختیاری)
```

### USSD و گزارش تحویل

```python
from gsm_sms import GsmModem

with GsmModem("/dev/ttyUSB0") as modem:
    modem.wait_for_network()

    # USSD: گرفتن مانده از اپراتور
    print(modem.send_ussd("*555#"))

    # ارسال با درخواست گزارش تحویل (TP-SRR)
    refs = modem.send_sms("+989120000000", "متن", request_status=True)

    # خواندن گزارش‌های تحویل رسیده
    for r in modem.read_status_reports():
        print(r.reference, r.recipient, r.delivered, r.status_text)
```

نمونه‌های کامل در پوشه‌ی [`examples/`](examples/) هستند.

---

## ۶) متدهای اصلی `GsmModem`

| متد | کار |
|------|-----|
| `send_sms(number, text, request_status=False)` | ارسال پیامک؛ خروجی: reference پیام‌ها |
| `send_ussd(code)` | اجرای کد USSD (مانده/شارژ) و گرفتن پاسخ |
| `read_status_reports()` | خواندن گزارش‌های تحویل |
| `read_all_sms(only_unread=False)` | خواندن پیام‌ها (چندتکه‌ای سرِ هم می‌شود) |
| `listen(callback, delete_after=True)` | دریافت بلادرنگ پیام‌های جدید |
| `wait_for_sms(poll_interval, timeout)` | صبر یک‌باره تا رسیدن پیام جدید |
| `delete(sms)` / `delete_sms(index)` / `delete_all_sms()` | حذف پیام |
| `unlock_sim(pin)` / `pin_status()` | باز کردن قفل سیم |
| `get_smsc()` / `set_smsc(number)` | شماره‌ی مرکز پیام |
| `modem_info()` | سازنده/مدل/فرم‌ور/IMEI |
| `signal_quality()` | کیفیت سیگنال (CSQ، عدد ۰ تا ۳۱) |
| `network_registered()` / `wait_for_network()` | وضعیت ثبت در شبکه |

---

## ۷) عیب‌یابی

- **`Permission denied` روی پورت** → کاربر را به گروه `dialout` اضافه کنید (بخش ۲).
- **`Timeout waiting for modem response`** → پورت اشتباه است؛ پورت دیگری (`ttyUSB1` و...) را امتحان کنید، یا baud را عوض کنید (`--baud 9600`).
- **سیم‌کارت PIN دارد** → هنگام ساخت `GsmModem(..., pin="1234")` یا با `--pin 1234` در CLI آن را بدهید.
- **پیام ارسال نمی‌شود (`+CMS ERROR`)** → شماره‌ی مرکز پیام (SMSC) روی سیم تنظیم نیست؛ با `modem.set_smsc("+98...")` تنظیمش کنید (شماره‌ی SMSC اپراتور خودتان).
- **گوشی اندرویدی پورت AT نمی‌سازد** → از یک دانگل GSM استفاده کنید؛ مطمئن‌ترین راه است.

---

## ۸) اجرای تست‌ها

تست‌های PDU بدون نیاز به سخت‌افزار اجرا می‌شوند:

```bash
pip install pytest
pytest -q
```

---

## جایگزین آماده

اگر نخواهید با AT command کار کنید، ابزار سیستمی [**Gammu**](https://wammu.eu/gammu/) و بایندینگ `python-gammu` هم همین کار را انجام می‌دهند:

```bash
sudo apt install gammu gammu-smsd
```

این پروژه عمداً فقط به `pyserial` وابسته است تا شفاف و قابل‌فهم بماند.
