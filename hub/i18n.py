"""The hub's languages: English (the keys), Persian, Arabic, Turkish.

t("English text", **values) gives the text in the language of the current request (set by the middleware in hub.py
from ?lang=, the lang cookie, or the browser's Accept-Language). Missing translations fall back to English.
The admin pages stay in English.
"""
from __future__ import annotations

import contextvars

LANGS = {"en": "English", "fa": "فارسی", "ar": "العربية", "tr": "Türkçe"}
RTL = {"fa", "ar"}
current: contextvars.ContextVar[str] = contextvars.ContextVar("lang", default="en")


def direction(lang: str) -> str:
    return "rtl" if lang in RTL else "ltr"


def pick(cookie: str, accept: str) -> str:
    if cookie in LANGS:
        return cookie
    for part in accept.split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in LANGS:
            return code
    return "en"


def t(text: str, **values) -> str:
    lang = current.get()
    out = TEXT.get(lang, {}).get(text, text) if lang != "en" else text
    return out.format(**values) if values else out


_EMAIL_CONFIRM = ("Hello {name},\n\nOpen this link to confirm your email and start using Alfred:\n{link}\n\n"
                  "It works for 48 hours. If you didn't sign up, ignore this email.")
_EMAIL_RESET = ("Hello {name},\n\nOpen this link to choose a new password (it also confirms your email):\n{link}\n\n"
                "It works for 2 hours. If you didn't ask for this, ignore this email.")
_CONFIRM_FIRST = "Confirm your email first: open the link we sent you. Didn't get it? Use \"Forgot your password\" to get a new one."
_NOT_SENT = "We couldn't send the email just now. Try \"Forgot your password\" in a few minutes to get a new link."

TEXT: dict[str, dict[str, str]] = {
    "fa": {
        "Windows 10 or 11.": "ویندوز ۱۰ یا ۱۱.",
        "Run the file. Windows may warn about an unknown publisher: choose More info, then Run anyway. Allow Alfred on private networks when asked, so your phone can reach it.":
            "فایل را اجرا کنید. ممکن است ویندوز درباره‌ی ناشر ناشناس هشدار دهد: More info و بعد Run anyway را بزنید. وقتی پرسید، به آلفرد در شبکه‌های خصوصی اجازه دهید تا گوشی‌تان به آن برسد.",
        "1 month": "۱ ماه", "2 months free": "۲ ماه رایگان", "Account": "حساب",
        "Alfred is shared by invitation.": "آلفرد با دعوت در دسترس است.",
        "Alfred runs on your own computer, with apps for your phone. Its brain is included: a model we host, or your own Claude, Codex or API key. Install it once; it keeps itself up to date from here.":
            "آلفرد روی کامپیوتر خودتان اجرا می‌شود و برای گوشی‌تان هم اپ دارد. مغزش همراهش است: مدلی که ما میزبانی می‌کنیم، یا Claude، Codex یا کلید API خودتان. یک بار نصبش کنید؛ از همین‌جا خودش را به‌روز نگه می‌دارد.",
        "Amount, exactly": "مبلغ، دقیقاً",
        "An admin approves new accounts, usually within a day.": "حساب‌های تازه را یک مدیر تأیید می‌کند، معمولاً ظرف یک روز.",
        "An admin will approve your account soon. Then sign in with your username and password.": "به‌زودی یک مدیر حساب شما را تأیید می‌کند. بعد با نام کاربری و رمزتان وارد شوید.",
        "Android 8 or newer.": "اندروید ۸ یا جدیدتر.", "Anyone can sign up.": "همه می‌توانند ثبت‌نام کنند.",
        "Ask the person who runs this site to set a new one for you.": "از گرداننده‌ی این سایت بخواهید رمز تازه‌ای برایتان بگذارد.",
        "Back": "بازگشت", "Change your password": "تغییر رمز", "Check your email": "ایمیلتان را ببینید",
        "Choose a new password": "رمز تازه‌ای انتخاب کنید", "Coming soon": "به‌زودی",
        _CONFIRM_FIRST: "اول ایمیلتان را تأیید کنید: پیوندی را که فرستادیم باز کنید. به دستتان نرسید؟ با «رمزتان را فراموش کرده‌اید؟» پیوند تازه بگیرید.",
        "Confirm your email for Alfred": "ایمیلتان را برای آلفرد تأیید کنید", "Continue with Google": "ادامه با گوگل",
        "Copied": "کپی شد", "Copy": "کپی", "Create account": "ساخت حساب", "Create an account": "یک حساب بسازید",
        "Create your account": "حسابتان را بسازید", "Current password": "رمز فعلی", "Download for {name}": "دانلود برای {name}",
        "Downloads": "دانلودها", "Email": "ایمیل",
        "Enter your email and we'll send a link to choose a new one.": "ایمیلتان را بنویسید تا پیوندی برای انتخاب رمز تازه بفرستیم.",
        "Expired": "منقضی شد", "Extend {plan}": "تمدید {plan}", "Forgot your password?": "رمزتان را فراموش کرده‌اید؟",
        "Free": "رایگان",
        "Free to start: Alfred's hosted brain with a daily allowance, or your own Claude, Codex or API key.":
            "شروع رایگان: مغز میزبانی‌شده‌ی آلفرد با سهمیه‌ی روزانه، یا Claude، Codex یا کلید API خودتان.",
        "Get {plan}": "خرید {plan}", "Good evening.": "عصر به‌خیر.",
        "Google sign-in didn't work. Try again.": "ورود با گوگل انجام نشد. دوباره امتحان کنید.",
        "Have an account?": "حساب دارید؟",
        _EMAIL_RESET: "سلام {name}،\n\nبرای انتخاب رمز تازه این پیوند را باز کنید (ایمیلتان را هم تأیید می‌کند):\n{link}\n\nتا ۲ ساعت کار می‌کند. اگر شما درخواست نداده‌اید، این ایمیل را نادیده بگیرید.",
        _EMAIL_CONFIRM: "سلام {name}،\n\nبرای تأیید ایمیل و شروع کار با آلفرد این پیوند را باز کنید:\n{link}\n\nتا ۴۸ ساعت کار می‌کند. اگر ثبت‌نام نکرده‌اید، این ایمیل را نادیده بگیرید.",
        "Home Screen app": "اپ صفحه‌ی اصلی", "How long": "مدت",
        "If that email has an account, a link is on its way.": "اگر این ایمیل حسابی داشته باشد، پیوند در راه است.",
        "If you already sent the money, it will still be found for two more hours. Otherwise start again from your page.":
            "اگر پول را فرستاده‌اید، تا دو ساعت دیگر هم پیدا می‌شود. وگرنه از صفحه‌ی خودتان دوباره شروع کنید.",
        "Install with <code>sudo apt install ./FILE</code>. Alfred starts by itself.": "با <code>sudo apt install ./FILE</code> نصب کنید. آلفرد خودش راه می‌افتد.",
        "Installed Alfreds use this key to fetch updates and to use Alfred's hosted brain. In Alfred, open the menu, choose <b>Set up updates</b> and paste it. Keep it to yourself.":
            "آلفردهای نصب‌شده با این کلید به‌روزرسانی می‌گیرند و از مغز میزبانی‌شده‌ی آلفرد استفاده می‌کنند. در آلفرد منو را باز کنید، <b>Set up updates</b> را بزنید و کلید را بچسبانید. آن را پیش خودتان نگه دارید.",
        "Network": "شبکه", "New accounts are approved by an admin.": "حساب‌های تازه را یک مدیر تأیید می‌کند.",
        "New email": "ایمیل تازه", "New here?": "تازه آمده‌اید؟", "New password": "رمز تازه", "Not published yet": "هنوز منتشر نشده",
        "Office": "اداره", "Only USDT on TRON reaches this address; other networks are lost.": "فقط USDT روی شبکه‌ی ترون به این آدرس می‌رسد؛ شبکه‌های دیگر از دست می‌روند.",
        "Open for {n} more minutes.": "تا {n} دقیقه‌ی دیگر باز است.",
        "Open the file on your phone and allow installing from your browser when asked.": "فایل را روی گوشی باز کنید و وقتی پرسید، نصب از مرورگر را اجازه دهید.",
        "Paid": "پرداخت شد", "Paid plans are coming soon.": "طرح‌های پولی به‌زودی.", "Paid. Thank you.": "پرداخت شد. ممنون.",
        "Password": "رمز", "Password (8+ characters)": "رمز (۸ نویسه یا بیشتر)", "Password changed.": "رمز عوض شد.",
        "Passwords need at least 8 characters.": "رمز دست‌کم ۸ نویسه لازم دارد.", "Pay": "پرداخت",
        "Pay with USDT on TRON (TRC20). Your plan starts as soon as the payment is confirmed, about a minute.":
            "با USDT روی ترون (TRC20) بپردازید. طرحتان به‌محض تأیید پرداخت، حدود یک دقیقه، فعال می‌شود.",
        "Pay {amount} USDT": "{amount} USDT بپردازید", "Pro": "حرفه‌ای", "Save": "ذخیره", "Save and sign in": "ذخیره و ورود", "Saved.": "ذخیره شد.",
        "Send exactly this amount: the last digits tell us it's yours. If your wallet adds a fee, make sure the amount that arrives is this.":
            "دقیقاً همین مبلغ را بفرستید: رقم‌های آخر نشان می‌دهند پرداخت مال شماست. اگر کیف پولتان کارمزد اضافه می‌کند، مطمئن شوید همین مبلغ می‌رسد.",
        "Send the link": "فرستادن پیوند", "Set up from your computer": "از کامپیوترتان راه بیندازید", "Sign in": "ورود",
        "Sign in to download Alfred and manage your plan.": "برای دانلود آلفرد و مدیریت طرحتان وارد شوید.", "Sign out": "خروج",
        "Sign up": "ثبت‌نام", "Team": "تیم", "Thanks": "ممنون", "Thanks.": "ممنون.", "Thanks. You are on the list.": "ممنون. در فهرست هستید.",
        "That email address doesn't look right.": "این نشانی ایمیل درست به نظر نمی‌رسد.",
        "That link is old or was used already.": "این پیوند قدیمی است یا قبلاً استفاده شده.",
        "That username and password don't match.": "نام کاربری و رمز با هم جور نیستند.", "That username is taken.": "این نام کاربری گرفته شده.",
        "The iPhone uses the Alfred on your computer. Install Alfred there first, then on the computer open the menu and choose <b>Pair a phone</b>: it shows the address to open in Safari.":
            "آیفون از آلفردِ روی کامپیوترتان استفاده می‌کند. اول آلفرد را آنجا نصب کنید، بعد روی کامپیوتر منو را باز کنید و <b>Pair a phone</b> را بزنید: نشانی‌ای را نشان می‌دهد که باید در سافاری باز کنید.",
        "There's already an account with that email. Sign in, or reset your password.": "با این ایمیل حسابی هست. وارد شوید یا رمزتان را بازنشانی کنید.",
        "This payment request expired": "این درخواست پرداخت منقضی شد", "To address": "به آدرس",
        "Today: {used} of {limit} brain requests": "امروز: {used} از {limit} درخواست مغز",
        "Too many sign-ups from here. Try again in an hour.": "ثبت‌نام‌های زیادی از اینجا شده. یک ساعت دیگر امتحان کنید.",
        "Too many tries. Wait a few minutes.": "تلاش‌ها زیاد شد. چند دقیقه صبر کنید.", "Ubuntu 22.04 or newer.": "اوبونتو ۲۲.۰۴ یا جدیدتر.",
        "Unzip, move Alfred to Applications, then right-click it and choose Open the first time.":
            "از حالت فشرده درآورید، آلفرد را به Applications ببرید و بار اول با کلیک راست Open را بزنید.",
        "Used to sign in and to reset your password.": "برای ورود و بازنشانی رمز به کار می‌رود.", "Username": "نام کاربری",
        "Username or email": "نام کاربری یا ایمیل",
        "Usernames are 2-32 letters, digits, dots, dashes or underscores.": "نام کاربری ۲ تا ۳۲ حرف، رقم، نقطه، خط تیره یا زیرخط است.",
        "Version": "نسخه", "Waiting for your payment; this page updates by itself.": "منتظر پرداخت شما هستیم؛ این صفحه خودش به‌روز می‌شود.",
        _NOT_SENT: "الان نتوانستیم ایمیل را بفرستیم. چند دقیقه دیگر با «رمزتان را فراموش کرده‌اید؟» پیوند تازه بگیرید.",
        "We couldn't send the email just now. Try again in a few minutes.": "الان نتوانستیم ایمیل را بفرستیم. چند دقیقه دیگر امتحان کنید.",
        "We sent a link to {email}. Open it to finish.": "پیوندی به {email} فرستادیم. برای تمام کردن بازش کنید.",
        "We'll email you a link to confirm your address.": "پیوندی برای تأیید نشانی‌تان ایمیل می‌کنیم.",
        "Your Alfred password": "رمز آلفرد شما", "Your Alfred uses the office model. Nothing to pay.": "آلفرد شما از مدل اداره استفاده می‌کند. پرداختی لازم نیست.",
        "Your account is waiting for an admin to approve it.": "حسابتان منتظر تأیید مدیر است.",
        "Your butler,<br>on every screen you own.": "پیشخدمت شما،<br>روی هر صفحه‌ای که دارید.",
        "Your current password isn't right.": "رمز فعلی‌تان درست نیست.", "Your key": "کلید شما", "Your plan: {plan}": "طرح شما: {plan}",
        "confirmed": "تأییدشده", "macOS 13 or newer.": "macOS ۱۳ یا جدیدتر.", "none yet": "هنوز ندارد", "not confirmed yet": "هنوز تأیید نشده",
        "or": "یا", "until {day}": "تا {day}", "{n} brain requests a day": "{n} درخواست مغز در روز", "{n} months": "{n} ماه",
        "{usd} USDT a month": "ماهی {usd} USDT", "{what} is on. Your Alfred has its new allowance right away.": "{what} فعال شد. آلفرد شما همین حالا سهمیه‌ی تازه را دارد.",
        "Your computers": "رایانه‌های شما",
        "Reaching your computer from anywhere (the relay) is part of the Pro plan.": "دسترسی به رایانه از هر جا (رله) بخشی از طرح Pro است.",
        "online": "آنلاین",
        "offline": "آفلاین",
        "last seen {when}": "آخرین بار {when}",
        "Forget": "فراموش کن",
        "Forget this computer? Its address stops working; it gets a new one the next time it connects.": "این رایانه فراموش شود؟ نشانی‌اش دیگر کار نمی‌کند و دفعه‌ی بعد که وصل شود نشانی تازه می‌گیرد.",
        "None yet. In Alfred on your computer, open Devices and turn on Reach from anywhere.": "هنوز هیچ. در آلفرد روی رایانه‌تان، «دستگاه‌ها» را باز کنید و «دسترسی از هر جا» را روشن کنید.",
        "Open a computer's address on your phone to use Alfred away from home. Your phone still needs to be paired with that computer.": "برای استفاده از آلفرد بیرون از خانه، نشانی رایانه را در گوشی باز کنید. گوشی همچنان باید با آن رایانه جفت شده باشد.",
        "Forgotten. Its old address no longer works.": "فراموش شد. نشانی قبلی‌اش دیگر کار نمی‌کند.",
        "Ask to pay another way": "درخواست پرداخت به روش دیگر",
        "Or reach us directly: {contact}": "یا مستقیم با ما در تماس باشید: {contact}",
        "Prefer another way to pay, like a bank transfer? Ask, and we'll write to you to arrange it; your plan starts once we've received the payment.": "روش دیگری برای پرداخت می‌خواهید، مثل کارت‌به‌کارت یا واریز بانکی؟ درخواست بدهید تا برای هماهنگی به شما پیام بدهیم؛ طرح شما پس از دریافت پرداخت فعال می‌شود.",
        "Sent. We'll write to you at {email} to arrange the payment.": "ارسال شد. برای هماهنگی پرداخت به {email} پیام می‌دهیم.",
        "You already asked; we'll be in touch soon.": "درخواست شما ثبت شده است؛ به‌زودی با شما تماس می‌گیریم.",
        "pay with USDT": "پرداخت با تتر (USDT)",
        "the contact details on your account": "اطلاعات تماس حساب شما",
        "Pick a plan and a term.": "یک طرح و مدت را انتخاب کنید.",
    },
    "ar": {
        "Windows 10 or 11.": "Windows 10 أو 11.",
        "Run the file. Windows may warn about an unknown publisher: choose More info, then Run anyway. Allow Alfred on private networks when asked, so your phone can reach it.":
            "شغّل الملف. قد يحذّر Windows من ناشر غير معروف: اختر More info ثم Run anyway. اسمح لألفريد بالشبكات الخاصة عند السؤال، ليصل إليه هاتفك.",
        "1 month": "شهر واحد", "2 months free": "شهران مجانًا", "Account": "الحساب",
        "Alfred is shared by invitation.": "ألفريد متاح بالدعوة.",
        "Alfred runs on your own computer, with apps for your phone. Its brain is included: a model we host, or your own Claude, Codex or API key. Install it once; it keeps itself up to date from here.":
            "يعمل ألفريد على حاسوبك، مع تطبيقات لهاتفك. عقله مشمول: نموذج نستضيفه، أو Claude أو Codex أو مفتاح API الخاص بك. ثبّته مرة واحدة؛ ويحدّث نفسه من هنا.",
        "Amount, exactly": "المبلغ بالضبط",
        "An admin approves new accounts, usually within a day.": "يوافق مسؤول على الحسابات الجديدة، عادةً خلال يوم.",
        "An admin will approve your account soon. Then sign in with your username and password.": "سيوافق مسؤول على حسابك قريبًا. بعدها سجّل الدخول باسم المستخدم وكلمة المرور.",
        "Android 8 or newer.": "أندرويد 8 أو أحدث.", "Anyone can sign up.": "يمكن لأي شخص التسجيل.",
        "Ask the person who runs this site to set a new one for you.": "اطلب من مدير هذا الموقع تعيين كلمة مرور جديدة لك.",
        "Back": "رجوع", "Change your password": "تغيير كلمة المرور", "Check your email": "تفقّد بريدك",
        "Choose a new password": "اختر كلمة مرور جديدة", "Coming soon": "قريبًا",
        _CONFIRM_FIRST: "أكّد بريدك أولًا: افتح الرابط الذي أرسلناه. لم يصلك؟ استخدم «نسيت كلمة المرور؟» للحصول على رابط جديد.",
        "Confirm your email for Alfred": "أكّد بريدك لألفريد", "Continue with Google": "المتابعة باستخدام Google",
        "Copied": "تم النسخ", "Copy": "نسخ", "Create account": "إنشاء الحساب", "Create an account": "أنشئ حسابًا",
        "Create your account": "أنشئ حسابك", "Current password": "كلمة المرور الحالية", "Download for {name}": "تنزيل لـ {name}",
        "Downloads": "التنزيلات", "Email": "البريد الإلكتروني",
        "Enter your email and we'll send a link to choose a new one.": "أدخل بريدك وسنرسل رابطًا لاختيار كلمة مرور جديدة.",
        "Expired": "منتهي", "Extend {plan}": "تمديد {plan}", "Forgot your password?": "نسيت كلمة المرور؟", "Free": "مجاني",
        "Free to start: Alfred's hosted brain with a daily allowance, or your own Claude, Codex or API key.":
            "ابدأ مجانًا: عقل ألفريد المستضاف بحصة يومية، أو Claude أو Codex أو مفتاح API الخاص بك.",
        "Get {plan}": "احصل على {plan}", "Good evening.": "مساء الخير.",
        "Google sign-in didn't work. Try again.": "لم ينجح تسجيل الدخول عبر Google. حاول مرة أخرى.", "Have an account?": "لديك حساب؟",
        _EMAIL_RESET: "مرحبًا {name}،\n\nافتح هذا الرابط لاختيار كلمة مرور جديدة (وهو يؤكّد بريدك أيضًا):\n{link}\n\nيعمل لمدة ساعتين. إن لم تطلب ذلك فتجاهل هذه الرسالة.",
        _EMAIL_CONFIRM: "مرحبًا {name}،\n\nافتح هذا الرابط لتأكيد بريدك والبدء باستخدام ألفريد:\n{link}\n\nيعمل لمدة 48 ساعة. إن لم تسجّل فتجاهل هذه الرسالة.",
        "Home Screen app": "تطبيق الشاشة الرئيسية", "How long": "المدة",
        "If that email has an account, a link is on its way.": "إن كان لهذا البريد حساب، فالرابط في الطريق.",
        "If you already sent the money, it will still be found for two more hours. Otherwise start again from your page.":
            "إن كنت أرسلت المبلغ، فسيُعثر عليه خلال ساعتين أخريين. وإلا فابدأ من جديد من صفحتك.",
        "Install with <code>sudo apt install ./FILE</code>. Alfred starts by itself.": "ثبّته بالأمر <code>sudo apt install ./FILE</code>. يبدأ ألفريد تلقائيًا.",
        "Installed Alfreds use this key to fetch updates and to use Alfred's hosted brain. In Alfred, open the menu, choose <b>Set up updates</b> and paste it. Keep it to yourself.":
            "تستخدم نسخ ألفريد المثبّتة هذا المفتاح لجلب التحديثات واستخدام عقل ألفريد المستضاف. في ألفريد افتح القائمة، واختر <b>Set up updates</b> والصقه. احتفظ به لنفسك.",
        "Network": "الشبكة", "New accounts are approved by an admin.": "يوافق مسؤول على الحسابات الجديدة.", "New email": "بريد جديد",
        "New here?": "جديد هنا؟", "New password": "كلمة مرور جديدة", "Not published yet": "لم يُنشر بعد", "Office": "المكتب",
        "Only USDT on TRON reaches this address; other networks are lost.": "يصل إلى هذا العنوان USDT على شبكة TRON فقط؛ أي شبكة أخرى تضيع.",
        "Open for {n} more minutes.": "متاح لمدة {n} دقيقة أخرى.",
        "Open the file on your phone and allow installing from your browser when asked.": "افتح الملف على هاتفك واسمح بالتثبيت من المتصفح عند السؤال.",
        "Paid": "مدفوع", "Paid plans are coming soon.": "الخطط المدفوعة قريبًا.", "Paid. Thank you.": "تم الدفع. شكرًا لك.",
        "Password": "كلمة المرور", "Password (8+ characters)": "كلمة المرور (8 أحرف أو أكثر)", "Password changed.": "تم تغيير كلمة المرور.",
        "Passwords need at least 8 characters.": "تحتاج كلمة المرور إلى 8 أحرف على الأقل.", "Pay": "ادفع",
        "Pay with USDT on TRON (TRC20). Your plan starts as soon as the payment is confirmed, about a minute.":
            "ادفع بـ USDT على TRON (TRC20). تبدأ خطتك فور تأكيد الدفع، خلال دقيقة تقريبًا.",
        "Pay {amount} USDT": "ادفع {amount} USDT", "Pro": "احترافي", "Save": "حفظ", "Save and sign in": "حفظ وتسجيل الدخول", "Saved.": "تم الحفظ.",
        "Send exactly this amount: the last digits tell us it's yours. If your wallet adds a fee, make sure the amount that arrives is this.":
            "أرسل هذا المبلغ بالضبط: الأرقام الأخيرة تخبرنا أنه لك. إن أضافت محفظتك رسومًا، فتأكد أن المبلغ الواصل هو هذا.",
        "Send the link": "أرسل الرابط", "Set up from your computer": "الإعداد من حاسوبك", "Sign in": "تسجيل الدخول",
        "Sign in to download Alfred and manage your plan.": "سجّل الدخول لتنزيل ألفريد وإدارة خطتك.", "Sign out": "تسجيل الخروج",
        "Sign up": "التسجيل", "Team": "فريق", "Thanks": "شكرًا", "Thanks.": "شكرًا.", "Thanks. You are on the list.": "شكرًا. أنت على القائمة.",
        "That email address doesn't look right.": "عنوان البريد هذا لا يبدو صحيحًا.", "That link is old or was used already.": "هذا الرابط قديم أو استُخدم من قبل.",
        "That username and password don't match.": "اسم المستخدم وكلمة المرور غير متطابقين.", "That username is taken.": "اسم المستخدم هذا مأخوذ.",
        "The iPhone uses the Alfred on your computer. Install Alfred there first, then on the computer open the menu and choose <b>Pair a phone</b>: it shows the address to open in Safari.":
            "يستخدم iPhone ألفريد الموجود على حاسوبك. ثبّت ألفريد هناك أولًا، ثم افتح القائمة على الحاسوب واختر <b>Pair a phone</b>: سيعرض العنوان الذي تفتحه في Safari.",
        "There's already an account with that email. Sign in, or reset your password.": "يوجد حساب بهذا البريد. سجّل الدخول، أو أعد تعيين كلمة المرور.",
        "This payment request expired": "انتهت صلاحية طلب الدفع هذا", "To address": "إلى العنوان",
        "Today: {used} of {limit} brain requests": "اليوم: {used} من {limit} طلبًا للعقل",
        "Too many sign-ups from here. Try again in an hour.": "تسجيلات كثيرة من هنا. حاول بعد ساعة.",
        "Too many tries. Wait a few minutes.": "محاولات كثيرة. انتظر بضع دقائق.", "Ubuntu 22.04 or newer.": "Ubuntu 22.04 أو أحدث.",
        "Unzip, move Alfred to Applications, then right-click it and choose Open the first time.":
            "فك الضغط، وانقل ألفريد إلى Applications، ثم انقر بزر الفأرة الأيمن واختر Open في المرة الأولى.",
        "Used to sign in and to reset your password.": "يُستخدم لتسجيل الدخول وإعادة تعيين كلمة المرور.", "Username": "اسم المستخدم",
        "Username or email": "اسم المستخدم أو البريد",
        "Usernames are 2-32 letters, digits, dots, dashes or underscores.": "اسم المستخدم من 2 إلى 32 حرفًا أو رقمًا أو نقطة أو شرطة أو شرطة سفلية.",
        "Version": "الإصدار", "Waiting for your payment; this page updates by itself.": "بانتظار دفعتك؛ تتحدّث هذه الصفحة تلقائيًا.",
        _NOT_SENT: "تعذّر إرسال البريد الآن. استخدم «نسيت كلمة المرور؟» بعد دقائق للحصول على رابط جديد.",
        "We couldn't send the email just now. Try again in a few minutes.": "تعذّر إرسال البريد الآن. حاول بعد بضع دقائق.",
        "We sent a link to {email}. Open it to finish.": "أرسلنا رابطًا إلى {email}. افتحه للإكمال.",
        "We'll email you a link to confirm your address.": "سنرسل إليك رابطًا لتأكيد عنوانك.",
        "Your Alfred password": "كلمة مرور ألفريد", "Your Alfred uses the office model. Nothing to pay.": "يستخدم ألفريد نموذج المكتب. لا شيء للدفع.",
        "Your account is waiting for an admin to approve it.": "حسابك بانتظار موافقة المسؤول.",
        "Your butler,<br>on every screen you own.": "خادمك الشخصي،<br>على كل شاشة تملكها.",
        "Your current password isn't right.": "كلمة المرور الحالية غير صحيحة.", "Your key": "مفتاحك", "Your plan: {plan}": "خطتك: {plan}",
        "confirmed": "مؤكَّد", "macOS 13 or newer.": "macOS 13 أو أحدث.", "none yet": "لا يوجد بعد", "not confirmed yet": "غير مؤكَّد بعد",
        "or": "أو", "until {day}": "حتى {day}", "{n} brain requests a day": "{n} طلب للعقل يوميًا", "{n} months": "{n} أشهر",
        "{usd} USDT a month": "{usd} USDT شهريًا", "{what} is on. Your Alfred has its new allowance right away.": "تم تفعيل {what}. حصل ألفريد على حصته الجديدة فورًا.",
        "Your computers": "حواسيبك",
        "Reaching your computer from anywhere (the relay) is part of the Pro plan.": "الوصول إلى حاسوبك من أي مكان (المُرحِّل) جزء من خطة Pro.",
        "online": "متصل",
        "offline": "غير متصل",
        "last seen {when}": "آخر ظهور {when}",
        "Forget": "انسَ",
        "Forget this computer? Its address stops working; it gets a new one the next time it connects.": "نسيان هذا الحاسوب؟ سيتوقف عنوانه عن العمل، وسيحصل على عنوان جديد عند اتصاله التالي.",
        "None yet. In Alfred on your computer, open Devices and turn on Reach from anywhere.": "لا يوجد بعد. في ألفريد على حاسوبك، افتح «الأجهزة» وفعّل «الوصول من أي مكان».",
        "Open a computer's address on your phone to use Alfred away from home. Your phone still needs to be paired with that computer.": "افتح عنوان الحاسوب على هاتفك لاستخدام ألفريد خارج المنزل. يجب أن يظل هاتفك مقترنًا بذلك الحاسوب.",
        "Forgotten. Its old address no longer works.": "تم النسيان. عنوانه القديم لم يعد يعمل.",
        "Ask to pay another way": "اطلب الدفع بطريقة أخرى",
        "Or reach us directly: {contact}": "أو تواصل معنا مباشرة: {contact}",
        "Prefer another way to pay, like a bank transfer? Ask, and we'll write to you to arrange it; your plan starts once we've received the payment.": "تفضّل طريقة دفع أخرى، مثل التحويل البنكي؟ اطلب ذلك وسنراسلك لترتيبه؛ تبدأ خطتك بمجرد استلامنا للدفعة.",
        "Sent. We'll write to you at {email} to arrange the payment.": "تم الإرسال. سنراسلك على {email} لترتيب الدفع.",
        "You already asked; we'll be in touch soon.": "لقد طلبت ذلك بالفعل؛ سنتواصل معك قريبًا.",
        "pay with USDT": "ادفع بـ USDT",
        "the contact details on your account": "بيانات الاتصال في حسابك",
        "Pick a plan and a term.": "اختر خطة ومدة.",
    },
    "tr": {
        "Windows 10 or 11.": "Windows 10 veya 11.",
        "Run the file. Windows may warn about an unknown publisher: choose More info, then Run anyway. Allow Alfred on private networks when asked, so your phone can reach it.":
            "Dosyayı çalıştırın. Windows bilinmeyen yayıncı uyarısı verebilir: More info, ardından Run anyway seçin. Sorulduğunda Alfred'e özel ağlarda izin verin, böylece telefonunuz ona ulaşabilir.",
        "1 month": "1 ay", "2 months free": "2 ay bedava", "Account": "Hesap",
        "Alfred is shared by invitation.": "Alfred davetle paylaşılır.",
        "Alfred runs on your own computer, with apps for your phone. Its brain is included: a model we host, or your own Claude, Codex or API key. Install it once; it keeps itself up to date from here.":
            "Alfred kendi bilgisayarınızda çalışır, telefonunuz için uygulamaları vardır. Beyni dahildir: bizim barındırdığımız bir model ya da kendi Claude, Codex veya API anahtarınız. Bir kez kurun; buradan kendini güncel tutar.",
        "Amount, exactly": "Tutar, tam olarak",
        "An admin approves new accounts, usually within a day.": "Yeni hesapları bir yönetici onaylar, genellikle bir gün içinde.",
        "An admin will approve your account soon. Then sign in with your username and password.": "Bir yönetici hesabınızı yakında onaylayacak. Sonra kullanıcı adınız ve parolanızla giriş yapın.",
        "Android 8 or newer.": "Android 8 veya daha yeni.", "Anyone can sign up.": "Herkes kayıt olabilir.",
        "Ask the person who runs this site to set a new one for you.": "Bu siteyi yöneten kişiden size yeni bir parola belirlemesini isteyin.",
        "Back": "Geri", "Change your password": "Parolanızı değiştirin", "Check your email": "E-postanızı kontrol edin",
        "Choose a new password": "Yeni bir parola seçin", "Coming soon": "Yakında",
        _CONFIRM_FIRST: "Önce e-postanızı onaylayın: gönderdiğimiz bağlantıyı açın. Gelmedi mi? Yeni bir bağlantı için \"Parolanızı mı unuttunuz?\" seçeneğini kullanın.",
        "Confirm your email for Alfred": "Alfred için e-postanızı onaylayın", "Continue with Google": "Google ile devam et",
        "Copied": "Kopyalandı", "Copy": "Kopyala", "Create account": "Hesap oluştur", "Create an account": "Hesap oluşturun",
        "Create your account": "Hesabınızı oluşturun", "Current password": "Mevcut parola", "Download for {name}": "{name} için indir",
        "Downloads": "İndirmeler", "Email": "E-posta",
        "Enter your email and we'll send a link to choose a new one.": "E-postanızı yazın, yeni parola seçmeniz için bir bağlantı gönderelim.",
        "Expired": "Süresi doldu", "Extend {plan}": "{plan} uzat", "Forgot your password?": "Parolanızı mı unuttunuz?", "Free": "Ücretsiz",
        "Free to start: Alfred's hosted brain with a daily allowance, or your own Claude, Codex or API key.":
            "Ücretsiz başlayın: günlük kotalı Alfred barındırılan beyni ya da kendi Claude, Codex veya API anahtarınız.",
        "Get {plan}": "{plan} al", "Good evening.": "İyi akşamlar.",
        "Google sign-in didn't work. Try again.": "Google ile giriş olmadı. Tekrar deneyin.", "Have an account?": "Hesabınız var mı?",
        _EMAIL_RESET: "Merhaba {name},\n\nYeni bir parola seçmek için bu bağlantıyı açın (e-postanızı da onaylar):\n{link}\n\n2 saat geçerlidir. Bunu siz istemediyseniz bu e-postayı yok sayın.",
        _EMAIL_CONFIRM: "Merhaba {name},\n\nE-postanızı onaylayıp Alfred'i kullanmaya başlamak için bu bağlantıyı açın:\n{link}\n\n48 saat geçerlidir. Kayıt olmadıysanız bu e-postayı yok sayın.",
        "Home Screen app": "Ana Ekran uygulaması", "How long": "Süre",
        "If that email has an account, a link is on its way.": "Bu e-postanın bir hesabı varsa, bağlantı yolda.",
        "If you already sent the money, it will still be found for two more hours. Otherwise start again from your page.":
            "Parayı zaten gönderdiyseniz iki saat daha bulunur. Yoksa sayfanızdan yeniden başlayın.",
        "Install with <code>sudo apt install ./FILE</code>. Alfred starts by itself.": "<code>sudo apt install ./FILE</code> ile kurun. Alfred kendiliğinden başlar.",
        "Installed Alfreds use this key to fetch updates and to use Alfred's hosted brain. In Alfred, open the menu, choose <b>Set up updates</b> and paste it. Keep it to yourself.":
            "Kurulu Alfred'ler güncellemeleri almak ve Alfred'in barındırılan beynini kullanmak için bu anahtarı kullanır. Alfred'de menüyü açın, <b>Set up updates</b> seçin ve yapıştırın. Kimseyle paylaşmayın.",
        "Network": "Ağ", "New accounts are approved by an admin.": "Yeni hesapları bir yönetici onaylar.", "New email": "Yeni e-posta",
        "New here?": "Yeni misiniz?", "New password": "Yeni parola", "Not published yet": "Henüz yayınlanmadı", "Office": "Ofis",
        "Only USDT on TRON reaches this address; other networks are lost.": "Bu adrese yalnızca TRON ağındaki USDT ulaşır; diğer ağlardan gönderilenler kaybolur.",
        "Open for {n} more minutes.": "{n} dakika daha açık.",
        "Open the file on your phone and allow installing from your browser when asked.": "Dosyayı telefonunuzda açın ve sorulduğunda tarayıcınızdan kuruluma izin verin.",
        "Paid": "Ödendi", "Paid plans are coming soon.": "Ücretli planlar yakında.", "Paid. Thank you.": "Ödendi. Teşekkürler.",
        "Password": "Parola", "Password (8+ characters)": "Parola (8+ karakter)", "Password changed.": "Parola değişti.",
        "Passwords need at least 8 characters.": "Parola en az 8 karakter olmalı.", "Pay": "Öde",
        "Pay with USDT on TRON (TRC20). Your plan starts as soon as the payment is confirmed, about a minute.":
            "TRON (TRC20) üzerinde USDT ile ödeyin. Planınız ödeme onaylanır onaylanmaz, yaklaşık bir dakikada başlar.",
        "Pay {amount} USDT": "{amount} USDT ödeyin", "Pro": "Pro", "Save": "Kaydet", "Save and sign in": "Kaydet ve giriş yap", "Saved.": "Kaydedildi.",
        "Send exactly this amount: the last digits tell us it's yours. If your wallet adds a fee, make sure the amount that arrives is this.":
            "Tam olarak bu tutarı gönderin: son haneler ödemenin size ait olduğunu gösterir. Cüzdanınız ücret ekliyorsa, ulaşan tutarın bu olduğundan emin olun.",
        "Send the link": "Bağlantıyı gönder", "Set up from your computer": "Bilgisayarınızdan kurun", "Sign in": "Giriş yap",
        "Sign in to download Alfred and manage your plan.": "Alfred'i indirmek ve planınızı yönetmek için giriş yapın.", "Sign out": "Çıkış yap",
        "Sign up": "Kayıt ol", "Team": "Takım", "Thanks": "Teşekkürler", "Thanks.": "Teşekkürler.", "Thanks. You are on the list.": "Teşekkürler. Listedesiniz.",
        "That email address doesn't look right.": "Bu e-posta adresi doğru görünmüyor.", "That link is old or was used already.": "Bu bağlantı eski ya da zaten kullanılmış.",
        "That username and password don't match.": "Kullanıcı adı ve parola eşleşmiyor.", "That username is taken.": "Bu kullanıcı adı alınmış.",
        "The iPhone uses the Alfred on your computer. Install Alfred there first, then on the computer open the menu and choose <b>Pair a phone</b>: it shows the address to open in Safari.":
            "iPhone, bilgisayarınızdaki Alfred'i kullanır. Önce Alfred'i oraya kurun, sonra bilgisayarda menüyü açıp <b>Pair a phone</b> seçin: Safari'de açılacak adresi gösterir.",
        "There's already an account with that email. Sign in, or reset your password.": "Bu e-postayla zaten bir hesap var. Giriş yapın ya da parolanızı sıfırlayın.",
        "This payment request expired": "Bu ödeme isteğinin süresi doldu", "To address": "Alıcı adres",
        "Today: {used} of {limit} brain requests": "Bugün: {limit} beyin isteğinden {used}",
        "Too many sign-ups from here. Try again in an hour.": "Buradan çok fazla kayıt yapıldı. Bir saat sonra deneyin.",
        "Too many tries. Wait a few minutes.": "Çok fazla deneme. Birkaç dakika bekleyin.", "Ubuntu 22.04 or newer.": "Ubuntu 22.04 veya daha yeni.",
        "Unzip, move Alfred to Applications, then right-click it and choose Open the first time.":
            "Arşivi açın, Alfred'i Applications klasörüne taşıyın, ilk seferde sağ tıklayıp Open seçin.",
        "Used to sign in and to reset your password.": "Giriş yapmak ve parolanızı sıfırlamak için kullanılır.", "Username": "Kullanıcı adı",
        "Username or email": "Kullanıcı adı veya e-posta",
        "Usernames are 2-32 letters, digits, dots, dashes or underscores.": "Kullanıcı adları 2-32 harf, rakam, nokta, tire veya alt çizgidir.",
        "Version": "Sürüm", "Waiting for your payment; this page updates by itself.": "Ödemeniz bekleniyor; bu sayfa kendiliğinden güncellenir.",
        _NOT_SENT: "E-postayı şu an gönderemedik. Birkaç dakika sonra yeni bağlantı için \"Parolanızı mı unuttunuz?\" seçeneğini kullanın.",
        "We couldn't send the email just now. Try again in a few minutes.": "E-postayı şu an gönderemedik. Birkaç dakika sonra tekrar deneyin.",
        "We sent a link to {email}. Open it to finish.": "{email} adresine bir bağlantı gönderdik. Bitirmek için açın.",
        "We'll email you a link to confirm your address.": "Adresinizi onaylamanız için size bir bağlantı göndereceğiz.",
        "Your Alfred password": "Alfred parolanız", "Your Alfred uses the office model. Nothing to pay.": "Alfred'iniz ofis modelini kullanıyor. Ödeme yok.",
        "Your account is waiting for an admin to approve it.": "Hesabınız bir yöneticinin onayını bekliyor.",
        "Your butler,<br>on every screen you own.": "Uşağınız,<br>sahip olduğunuz her ekranda.",
        "Your current password isn't right.": "Mevcut parolanız doğru değil.", "Your key": "Anahtarınız", "Your plan: {plan}": "Planınız: {plan}",
        "confirmed": "onaylı", "macOS 13 or newer.": "macOS 13 veya daha yeni.", "none yet": "henüz yok", "not confirmed yet": "henüz onaylanmadı",
        "or": "veya", "until {day}": "{day} tarihine kadar", "{n} brain requests a day": "günde {n} beyin isteği", "{n} months": "{n} ay",
        "{usd} USDT a month": "ayda {usd} USDT", "{what} is on. Your Alfred has its new allowance right away.": "{what} etkin. Alfred'iniz yeni kotasını hemen aldı.",
        "Your computers": "Bilgisayarlarınız",
        "Reaching your computer from anywhere (the relay) is part of the Pro plan.": "Bilgisayarınıza her yerden erişim (aktarıcı) Pro planına dahildir.",
        "online": "çevrimiçi",
        "offline": "çevrimdışı",
        "last seen {when}": "son görülme {when}",
        "Forget": "Unut",
        "Forget this computer? Its address stops working; it gets a new one the next time it connects.": "Bu bilgisayar unutulsun mu? Adresi çalışmayı bırakır; bir sonraki bağlantıda yeni bir adres alır.",
        "None yet. In Alfred on your computer, open Devices and turn on Reach from anywhere.": "Henüz yok. Bilgisayarınızdaki Alfred'de Cihazlar'ı açın ve Her yerden erişim'i açın.",
        "Open a computer's address on your phone to use Alfred away from home. Your phone still needs to be paired with that computer.": "Alfred'i evden uzakta kullanmak için bilgisayarın adresini telefonunuzda açın. Telefonunuzun yine de o bilgisayarla eşleşmiş olması gerekir.",
        "Forgotten. Its old address no longer works.": "Unutuldu. Eski adresi artık çalışmıyor.",
        "Ask to pay another way": "Başka bir yolla ödemeyi iste",
        "Or reach us directly: {contact}": "Ya da bize doğrudan ulaşın: {contact}",
        "Prefer another way to pay, like a bank transfer? Ask, and we'll write to you to arrange it; your plan starts once we've received the payment.": "Banka havalesi gibi başka bir ödeme yolu mu tercih edersiniz? İsteyin, ayarlamak için size yazalım; planınız ödemeyi aldığımızda başlar.",
        "Sent. We'll write to you at {email} to arrange the payment.": "Gönderildi. Ödemeyi ayarlamak için {email} adresine yazacağız.",
        "You already asked; we'll be in touch soon.": "Zaten istediniz; yakında sizinle iletişime geçeceğiz.",
        "pay with USDT": "USDT ile öde",
        "the contact details on your account": "hesabınızdaki iletişim bilgileri",
        "Pick a plan and a term.": "Bir plan ve süre seçin.",
    },
}
