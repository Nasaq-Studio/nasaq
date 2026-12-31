# Nasaq Studio

## Talk to Nasaq

Start Docker Desktop with Linux containers. Use Python 3.12 or `uv`. In PowerShell, run

```powershell
Set-Location -LiteralPath 'D:\Digital Human'
.\start.ps1
Get-Content -Raw 'D:\Digital Human\.local\owner_password'
```

Use the last command privately if you need the original password. Open [the studio](http://127.0.0.1:18080/) in Chrome or Edge and sign in. First startup downloads roughly 1.3 GB of pinned model weights plus Docker images and dependencies. Subsequent starts verify the weights locally. No GPU or API key is required. The CPU model may take a while to load. Check **Activity** for readiness.

1. Click **Listen** to hear the greeting. Use **Talk to Nasaq** for one turn. Allow the microphone and pause to send, or click **Finish turn**. Recording stops after 28 seconds. If the text box already contains a message, the transcript is appended for editing.
2. **Hands-free** starts a voice conversation and reopens the mic after each spoken reply. Use the square Stop button or Escape to end it. Hiding the tab also stops capture. Stopping playback cannot undo a message or a draft already submitted. The corner button enlarges the character.
3. Choose **Qwen · Local** to keep the whole exercise on this device. Try `Remember the website is called Moon.` then `What is the website called?` Next try `Draft three acceptance tests for Moon.` Open **Review saved draft** to inspect it. `What are you working on today?` checks the actual project queue. Only explicit commands save notes or create drafts. Everything else is conversational. Everyday Arabic such as `اكتب لي مسودة`, `افتكر إن` and `بتعمل إيه` works too, and a question such as `تذكر اسم الموقع؟` is never saved as a note.
4. The studio starts in **عربي** and remembers the language you choose. Click **Test voice** below the microphone to hear a sample without sending a message, using the microphone or creating a chat entry. The first Arabic playback loads the voice on the CPU. Choose **EN** for English input and speech through an installed [local browser voice](https://developer.mozilla.org/en-US/docs/Web/API/SpeechSynthesisVoice/localService). **Listen** replays an existing reply. Without WebGL the studio shows a still portrait.
5. Use **Workspace** for the Arabic project and review screens. The project menu switches the studio history.

### Arabic voice

The web container runs [Piper](https://github.com/OHF-Voice/piper1-gpl) with the [Kareem medium voice](https://huggingface.co/rhasspy/piper-voices/blob/b35e8d70c72a6e090b48d2886a80bce91d8a9593/ar/ar_JO/kareem/medium/MODEL_CARD). It uses a Jordanian Arabic voice even when a reply is written in Egyptian Arabic. Vowel sounds, dialect and English terms may be imperfect. No Arabic OS language pack or speech API key is required. The signed-in browser requests short phrases from the same local server and plays uncached WAV audio. The avatar estimates mouth movement using playback time and volume. **Stop**, **Mute** or hiding the tab cancels playback.

The startup script verifies the roughly 63 MB voice and configuration files under `.local`. The [Piper runtime](https://pypi.org/project/piper-tts/1.9.3/) is GPL-3.0-or-later. Review the voice card and [training dataset](https://github.com/AliMokhammad/arabicttstrain/) separately before distributing a product.

The character blinks and uses approximate speech movements driven by text and browser timing. It cannot see your camera or desktop. Recognition and model responses can be wrong. Verify the transcript and review drafts. The studio does not send mail, apply to jobs, browse external sites, run generated commands or make payments.

## Model selection and privacy

The selector above the character controls typed and spoken turns. This browser remembers your selection when storage is available. With a configured dl key, the first selection is **DeepSeek · Cloud**. Without one the studio starts in **Qwen · Local**. Check the selector before you speak, especially in a new browser. A label beside each saved reply tells you which service produced it.

- **DeepSeek · Cloud** sends text to [dl.new](https://dl.new/free), which routes it to an inference provider. Each request includes the system instructions, your current prompt or speech transcript, and up to four recent cloud exchanges for the current project, recorded since a note was last retired. The model is DeepSeek V4.1 Flash 1214. Raw microphone audio stays local. Read the [privacy policy](https://dl.new/privacy) and [plan terms](https://dl.new/terms) before using sensitive data. The free plan has a weekly limit.
- **Share project notes** starts off. Enabling it includes excerpts of up to five active notes in subsequent cloud requests until you disable it, switch models, reload or change projects. Disabling it also excludes previous cloud turns that used that option. It cannot recall content already sent. While sharing is off, the studio shows how many saved notes DeepSeek cannot see. Local exchanges and local fallback replies never enter automatic cloud context.
- **Qwen · Local** uses local inference and active notes. It can use recent project exchanges including earlier cloud replies. Recognized memory and status commands use local database operations in either mode.
- The app makes one local attempt if a cloud call times out, hits a quota or loses connectivity. The reply then shows **Qwen · Cloud unavailable**. The original cloud request may have reached the provider. Choose local mode explicitly for private text. Activity indicates whether the cloud key is configured, without polling the paid endpoint.

### Optional dl connection for a fresh installation

For an eligible owner already signed in with the dl CLI, run the following from the project directory after the initial startup. The import reads the CLI's API key into the ignored file `.local/dl_key`. Only the web service mounts it as a Compose secret. Keep the file and CLI output private. It is a plaintext copy on the host. Do not commit or share the directory.

```powershell
uv run --no-project --python 3.12 python ops/connect_dl.py
docker compose up -d --no-build --force-recreate --no-deps --wait web
```

Run the same steps after key rotation. To disconnect this installation, stop the web service, empty the local copy and recreate the web container. This leaves your dl account and other devices unchanged.

```powershell
docker compose stop web
Clear-Content -LiteralPath .\.local\dl_key
docker compose up -d --no-build --force-recreate --no-deps --wait web
```

## Implementation and assets

- `client/` contains the 3D rig, microphone and playback code. The web image uses the bundled `desk/static/room.js`. After changing JavaScript run `npm ci`, `npm run build`, then `.\start.ps1`. The model is [Microsoft Rocketbox](https://github.com/microsoft/Microsoft-Rocketbox/tree/0943055db6ec570bcef9f2c8b41c9e5467c808f9) Male Adult 04, rendered with [Three.js](https://github.com/mrdoob/three.js). MIT notices are in `desk/static/avatar/`.
- `ops/models.py` verifies both downloads. [Qwen3 1.7B Q4_K_M](https://huggingface.co/unsloth/Qwen3-1.7B-GGUF) runs on the private [llama.cpp](https://github.com/ggml-org/llama.cpp) service. [Multilingual Whisper base](https://huggingface.co/ggerganov/whisper.cpp) runs through [pywhispercpp](https://github.com/absadiki/pywhispercpp) in the web process. The app processes audio in memory. The text of completed exchanges stays in PostgreSQL.
- `desk/studio.py` handles authenticated requests. `desk/commands.py` recognizes explicit requests. `desk/conversation.py` checks permissions and writes completed exchanges, notes and drafts. `desk/inference.py` uses up to four recent chat or draft exchanges since a note was last retired and excerpts from up to five active notes. The page restores 40 exchanges. Retiring a note does not erase historical records. Keep sensitive data out of this single-owner development instance.

## مساحة العمل المحلية

نسخة لمشغّل واحد من [المخطط التقني](digital-human-technical-blueprint.md). يتيح الاستوديو الاختيار بين Qwen على الجهاز وDeepSeek عبر dl.new. في الوضع السحابي تُرسَل الرسالة أو نص التسجيل وسياق المحادثة السحابية إلى مزوّد خارجي. تبقى مشاركة ملاحظات المشروع معطلة افتراضيًا. تستخدم طلبات لوحة العمل العربية قوالب محلية للتوثيق واختبارات القبول.

## التشغيل في Windows

المتطلبات هي Docker مع حاويات Linux وCompose، و`uv` أو Python 3.12. يحتاج البناء الأول إلى الإنترنت لتنزيل الصور والحزم. نفّذ من PowerShell في مجلد المشروع.

```powershell
.\start.ps1
Get-Content -Raw .\.local\owner_password
```

افتح [مساحة العمل](http://127.0.0.1:18080/) وأدخل كلمة المرور محليًا. اسم الحساب `owner` مضمّن في صفحة الدخول. تُنشأ بيانات الدخول عند التهيئة الأولى. لا تشارك محتويات `.local` أو تضعها في Git. لا تعدّل الملفات يدويًا لتغيير كلمات المرور، فالحسابات القائمة لا تُعاد تهيئتها عند التشغيل. إن غيّرت كلمة مرور المالك عبر `docker compose exec web python manage.py changepassword owner` تتوقف كلمة المرور الأولية عن العمل.

للتشغيل على Linux من مجلد المشروع استخدم الأوامر التالية.

```bash
python3 ops/setup_secrets.py
python3 ops/models.py
docker compose build web
docker compose up -d --no-build --wait web worker
```

## تجربة قصيرة

1. اختر «المشاريع والذاكرة» وأضف مشروعًا باسم «تجربة التثبيت».
2. أضف معلومة «بيئة الاختبار Ubuntu» واربطها بمصدر «مواصفات التجربة».
3. اختر «طلب جديد» ثم «توثيق البرمجيات»، واستخدم المرجع `demo-01` والوصف «أحتاج خطوات تثبيت حزمة واختبار نجاحها».
4. يراجع العامل الطابور كل ثلاث ثوانٍ عند الخمول. تظهر المسودة ومراجعها في صفحة الطلب. افتح «تحرير المسودة» واحفظ تعديلًا قبل اعتماده.
5. أضف معلومة جديدة من صفحة المشروع قبل قبول المسودة. يمنع التطبيق اعتماد النسخة القديمة ويتيح إعداد نسخة جديدة. احفظ أي تعديلات مهمة قبل إعادة الإعداد. تُعاد كتابة مسودات الاستوديو بنموذج Qwen المحلي دائمًا، حتى إن كتب DeepSeek النسخة الأولى. تستخدم طلبات لوحة العمل القالب المحلي.
6. راجع «سجل النشاط». الاعتماد داخلي ونهائي لهذه النسخة. لا يرسل رسالة أو ينشئ التزامًا. لتجربة طلب مختلف استخدم مرجعًا آخر.

## التشغيل والصيانة

```powershell
docker compose ps
docker compose logs --tail 50 worker web
docker compose stop worker
docker compose start worker
docker compose stop
.\start.ps1
```

زر إيقاف العامل في اللوحة يحفظ التوقف في القاعدة بين مرات التشغيل. أزرار التحكم لا تلغي العمل المنتهي. يبقى سجل المشاريع والنسخ في حجم PostgreSQL المسمى `nasaq_database`. تجنّب حذف الأحجام. لا توجد نسخ احتياطية مجدولة حاليًا. لا تنشر الواجهة على الإنترنت. عنوان الاستماع مقيد بـ `127.0.0.1`، وعامل المسودات على شبكة داخلية.

### البروفايدرز والبيئة

من صفحة «البروفايدرز» على `/admin/` تضيف Anthropic أو أي خدمة متوافقة مع OpenAI، وتحفظ مفتاحها، وتجلب موديلاتها وتختبرها وتضبط أسعارها، ثم تفعّلها أو تعطّلها. **الاستوديو لا يستخدمها بعد**، وما زال يعمل بـ Qwen وDeepSeek كما هو موضح أعلاه.

- تطلب شاشات الإضافة والتعديل الباسورد من جديد كل 10 دقائق، ويُقفل التأكيد 5 دقائق بعد 5 محاولات خاطئة.
- اختبار الموديل نداء حقيقي قد يحاسبك عليه البروفايدر. حد الصرف الشهري يُحفظ ولا يوقف النداءات بعد.
- البروفايدر لا يُحذف حفاظًا على سجل النشاط. عطّله أو احذف مفتاحه.
- يحدد `NASAQ_ENV` البيئة بقيمة `development` أو `production`. **غيابه يعني الإنتاج.** يضبطه `compose.yaml` على التطوير لأنه مقيد بالجهاز المحلي.
- في الإنتاج لا يبدأ التطبيق إذا كان فيه بروفايدر مفعّل يعمل باشتراك أو بعنوان محلي.
- تُشفّر المفاتيح بالملف `.local/provider_key` الذي ينشئه `start.ps1`. **ضياعه يعني إعادة إدخال كل المفاتيح.** احتفظ بنسخة منه بعيدًا عن نسخة القاعدة.
- تغيير عنوان البروفايدر يحذف مفتاحه ويعطّله، حتى لا يُرسل المفتاح إلى جهة أخرى.

### الاختبارات

```powershell
.\start.ps1 -Test
uvx ruff check .
uvx ruff format --check .
docker compose exec web python manage.py makemigrations --check --dry-run
```

يستخدم الاختبار قاعدة PostgreSQL مؤقتة منفصلة على شبكة اختبار. يشمل التزامن وعزل ذاكرة المشاريع وحماية المراجعة القديمة وفشل التوليد واستعادة المسار بعد الإيقاف، مع اختبار للواجهات عبر عميل Django. الاختبارات الآلية لا تقيس جودة الصياغة أو جدواها التجارية.

### خريطة الشيفرة

| المسار | المسؤولية |
|---|---|
| `desk/identity.py` | اسم الخدمة وإصدار الهوية والإفصاح الثابت |
| `desk/commands.py` | تمييز أوامر المالك الصريحة بالعربية والإنجليزية |
| `desk/agent.py` | توليد النص بخطوات محددة دون تشغيل أي مدخل كتعليمات |
| `desk/models.py` و`desk/migrations/` | بنية البيانات وقيود التفرد وترقيات المخطط |
| `desk/services.py` | قفل الطلبات، إدارة الذاكرة والإصدارات، القرار وسجل الأحداث في معاملات ذرية |
| `desk/management/commands/` | تهيئة المالك وأمر العامل |
| `desk/providers.py` و`desk/vault.py` | إعدادات البروفايدرز وقاعدة البيئة وتشفير المفاتيح |
| `desk/adapters.py` و`desk/gateway.py` | الاتصال بالبروفايدرز وتوحيد الردود والأخطاء واختبار الاتصال |
| `desk/portal.py` | شاشات البروفايدرز والموديلات وتأكيد الباسورد |
| `desk/forms.py` و`desk/views.py` | التحقق من المدخلات ومسارات الويب |
| `desk/templates/` و`desk/static/` | واجهة عربية بموارد محلية، مع ترخيص خط IBM Plex في `plex-license.txt` |
| `nasaq/` و`ops/` | الإعدادات وأسرار الخدمات وتهيئة PostgreSQL |

بعد تحديث `requirements.in` أعد توليد ملف الاعتمادات المثبّتة بالبصمات ثم أعد الاختبارات والبناء.

```powershell
uv pip compile requirements.in --universal --python-version 3.12 --generate-hashes -o requirements.txt
.\start.ps1 -Test
.\start.ps1
```

## حدود الإصدار

- الذاكرة أحدث خمس حقائق نشطة للمشروع. الاستبعاد يمنع الاستخدام اللاحق ويُبقي النسخ الماضية للمراجعة.
- الهوية ثابتة في الشيفرة. عند تغيير النص العام ارفع رقم الإصدار ليُرفض اعتماد المسودات السابقة. يحتفظ كل إصدار بنص الإفصاح وقت إنشائه.
- المالك هو المستخدم الوحيد. يستطيع مسؤول القاعدة تعديل سجل النشاط المحلي. يتطلب دعم عدة مالكين آلية إضافية لعزل بياناتهم.
- ينشئ العامل القوالب القصيرة داخل معاملة. يجري الاستوديو استدعاء النموذج المحلي قبل المعاملة، ثم يتحقق من إصدار الذاكرة وحالة الإيقاف قبل حفظ المسودة. راجع الأقسام 10 و11 و15 من [التقرير التفاعلي](digital-human-technical-blueprint.html).
