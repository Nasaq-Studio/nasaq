# Nasaq Studio

## Start

Start Docker Desktop with Linux containers. Use Python 3.12 or `uv`. In PowerShell, run

```powershell
Set-Location -LiteralPath 'D:\Digital Human'
.\start.ps1
Get-Content -Raw 'D:\Digital Human\.local\owner_password'
```

Use the last command privately if you need the original password. Open [the page](http://127.0.0.1:18080/) in Chrome or Edge and choose **دخول**. The user is `owner`. First startup downloads roughly 200 MB of pinned speech models plus Docker images and dependencies. Subsequent starts verify the weights locally. No GPU is required. Then choose a model as described in [AI models](#ai-models). Until you do, notes and status work but chat and drafts do not.

Everything happens on one page, in Arabic:

- **The conversation**, on the right, holds his steps with their reasons, his questions and your replies. There is one text box. Its label says what it does now: start work, guide, answer or correct. If the situation changes while you write, your text stays and is not sent until you confirm it.
- **His screen** fills the rest. It shows what matters now: what is missing in the setup, the page that he sees, the exact form that waits for your approval, or the result.
- **الكلام** in the header brings the 3D character closer. Press the microphone button, speak, and pause to send. Recording stops after 28 seconds. **محادثة مستمرة** reopens the microphone after each spoken reply until you press Stop or Escape, or leave. Work in the browser continues meanwhile.
- **شغله** and **الإعدادات** open a panel over the page with missions, lessons, drafts, projects, notes, the log and every setting. An address such as `/admin/` opens its panel too. Settings that need a recent sign-in go to Idenplane and come back.
- Ctrl+K searches the commands and pages. Your name, at the other end of the header, is used to greet you.

In the talking mode, try `Remember the website is called Moon.` then `What is the website called?` The model can answer only if its provider is allowed to see project notes. `Draft three acceptance tests for Moon.` creates a draft to review. Only explicit commands save notes or create drafts. Everyday Arabic such as `اكتب لي مسودة`, `افتكر إن` and `بتعمل إيه` works too, and a question such as `تذكر اسم الموقع؟` is never saved as a note. The line above the chat holds the project, model and language.

### Voices

Replies are read by the voices on this device until you choose others in the persona's settings at `/admin/persona/`. Two providers have Egyptian voices:

- **Gemini** has 92 of them, for men and women from 22 to 73. Create a key in [Google AI Studio](https://aistudio.google.com/apikey).
- [Azure Speech](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support?tabs=tts) has `ar-EG-SalmaNeural` and `ar-EG-ShakirNeural`. Create a Speech resource and copy its key and region.

1. At `/admin/`, add the provider with its key and enable it. For Azure also fetch the list, add a voice, enter its price per million characters and enable it.
2. In the persona's settings choose the provider and the voice for each language, listen and save.

- The provider receives the text of each reply that it reads. Azure gets one sentence at a time. Gemini gets the whole reply in one request, and playback starts while the rest is being made. Nasaq stores no audio.
- On 2 January 2027 a free Gemini key allowed 3 requests a minute and 10 a day for each of its two speech models. Nasaq uses the second when the first is used up, which makes about 20 replies a day. Google uses the text of free requests to improve its products. The price of a new Gemini voice is an estimate of the paid one. Set it to zero for a free key.
- The server checks the stored reply first. Replies written with notes, and replies that show project data, go to the provider only if you allow it in its settings. Replies of a local model never do.
- The local voice takes over for those replies, when the provider fails, and at the monthly spending limit. After a failure the provider is tried again a minute later.

### Local Arabic voice

The web container runs [Piper](https://github.com/OHF-Voice/piper1-gpl) with the [Kareem medium voice](https://huggingface.co/rhasspy/piper-voices/blob/b35e8d70c72a6e090b48d2886a80bce91d8a9593/ar/ar_JO/kareem/medium/MODEL_CARD). It uses a Jordanian Arabic voice even when a reply is written in Egyptian Arabic. Vowel sounds, dialect and English terms may be imperfect. No Arabic OS language pack or speech API key is required. The signed-in browser requests short phrases from the same local server and plays uncached WAV audio. The avatar estimates mouth movement using playback time and volume. **Stop**, **Mute** or hiding the tab cancels playback.

The startup script verifies the roughly 63 MB voice and configuration files under `.local`. The [Piper runtime](https://pypi.org/project/piper-tts/1.9.3/) is GPL-3.0-or-later. Review the voice card and [training dataset](https://github.com/AliMokhammad/arabicttstrain/) separately before distributing a product.

The character blinks and uses approximate speech movements driven by text and browser timing. It cannot see your camera or desktop. Recognition and model responses can be wrong. Verify the transcript and review drafts. The studio does not send mail, apply to real jobs, open external sites, run generated commands or make payments.

## His look

Open **الإعدادات**, then **الشكل**. Choose one of the 12 ready figures, or have one made from your photo. The first figure is the default.

A figure from a photo needs an enabled model that can draw: a Codex subscription in development, or an OpenAI API key.

1. Choose a clear photo from the front. The browser finds the face on your computer and cuts the photo.
2. Confirm that the photo is yours and that it may go to OpenAI. The worker sends it with the figure's texture maps, and OpenAI draws the head and the clothes. This took about a minute with a subscription.
3. The page fits the drawings to the figure. Keep it open until then, or open it again later. The photo is then deleted from the database. The figure stays until you delete it.

Only use a photo of yourself. The result resembles you but is not exact, especially from the side. Drawing counts towards your subscription's limits or your API bill, and it appears in **الاستهلاك**. The OpenAI API path is covered by tests with a substitute server, not by a real key.

## AI models

No model is built in. Open **الإعدادات**, then **الموديلات**:

1. Add Anthropic or any OpenAI-compatible service with its API key. In development you can use your [own subscription](#subscriptions-in-development) instead.
2. Add a model, test it, then enable both the model and the provider.
3. Under **الموديل المستخدم**, choose the model for chat, the model for drafts and an optional fallback for each.

Changes apply to the next message, without a restart. The model choice above the chat can override both choices with any enabled model. A label beside each reply names the model that wrote it.

### What a model receives

- The system instructions, your message or speech transcript, and up to 12 recent exchanges (four for a local model) in the current project since a note was last retired. This includes exchanges answered by a different provider. Raw microphone audio stays local.
- Your active notes for that project and the general ones, up to 16 KB, only if you allowed that provider to see notes. This starts off. Turning it off also excludes earlier replies that were written with notes. It cannot recall what was already sent.
- Exchanges answered by a model on a private address are never sent to an outside provider. If you choose an outside provider as the fallback of a local model, it does receive your new message.
- Refreshing a studio draft sends its request to the current draft model.
- **Suggested notes** are off until you choose a model for them at `/admin/suggestions/`. After 10 quiet minutes the worker sends your new messages, without the replies, in one call. Each message is read once, and nothing written before you turned it on is read. The rules above apply, and messages that look like they hold a password, key, phone or card number are skipped. That check cannot catch everything. A suggestion reaches no model until you save it on the project's page.

The fallback runs once, when the main model times out, cannot be reached or is rate limited. It does not run after a rejected key, an empty balance or a refusal, so those problems stay visible. The first request may still have reached and been billed by the main provider. A model picked in the studio has no fallback.

### Subscriptions in development

On this Windows computer, Nasaq can answer through the Claude Code and Codex programs you are already signed in to. Run:

```powershell
.\start.ps1 -Subscriptions
```

Then add **اشتراك Claude** or **اشتراك ChatGPT** in the portal. It needs no key.

- `ops/bridge.py` runs on the host, listens only on `127.0.0.1:18081` and requires a secret token. The containers never receive your sign-in, and the service never reads the sign-in files.
- Each message starts the official program in an empty temporary folder with its tools, plugins and personal settings turned off. API keys in your environment are not passed on. If the program still reports a tool call, it is ended and its answer is rejected.
- One message runs at a time, for up to 110 seconds. Messages count toward the same plan limits as your own work. Codex adds roughly 7,000 input tokens to each one.
- The service stops when you sign out or restart Windows. Run the command again, or run `.\start.ps1 -AtSignIn` once to start it with Windows (`-NotAtSignIn` undoes it). Until it is back, a mission waits and goes on by itself. See also `python ops/bridge.py status` and `python ops/bridge.py stop`. Its log, `.local/bridge.log`, holds times and result codes, never text.
- This is for the owner's own use while developing. Production refuses to start with a subscription enabled, so use API keys there or as soon as anyone else uses the app.

Tested with Claude Code 2.1.358 and Codex 0.180.0. An update can change their options or output. If answers start failing, test the model in the portal.

### Optional local model

`.\start.ps1 -LocalModel` also downloads and runs [Qwen3 1.7B Q4_K_M](https://huggingface.co/unsloth/Qwen3-1.7B-GGUF) on the private [llama.cpp](https://github.com/ggml-org/llama.cpp) service. It needs a 1.1 GB download and about 2 GB of memory. Add it as an OpenAI-compatible provider with the address `http://brain:8080/v1` and the model `qwen3-1.7b`. Stop it with `docker compose stop brain`.

### Upgrading from the built-in models

The upgrade adds the former Qwen and DeepSeek choices as disabled providers if your chats used them. Until you enable and choose a model, chat and drafts do not answer. Qwen also needs `.\start.ps1 -LocalModel`, and DeepSeek needs its key entered again. The app no longer reads `.local/dl_key`. Existing chats and drafts keep their content and source labels. Back up the database first, because the previous version cannot use the upgraded database.

## Work in a browser

Nasaq has its own browser and works on the websites that you add, each with an account of its own. Start with a practice marketplace.

1. Start the simulator, a separate program that listens on `http://127.0.0.1:8200`.
2. At `/admin/browser/`, add the site with the address `http://simulator.test`, the sign-in page `/login/` and his account there. Then choose a model, describe your skills, prices and time, and enable the browser.
3. On the main page, write a goal and follow each step with a picture of the page.

- It reads, follows links and types by itself. Any button that submits a form which changes data waits for you, unless you gave it [permission](#files-permissions-and-routines), and you see exactly what it sends. If the page changes before it is sent, nothing is sent and it asks again.
- When you correct it or answer a question, tick **افتكرها للمرات الجاية** to keep a lesson, and word it as a general rule. Later missions receive your lessons, and you can remove them under **شغله**.
- The browser is Chromium in the `browser` container, separate from your own browser, sign-ins and files. Each session resolves only the address of its site and drops any data-changing request you did not approve. A second session only reads the watched pages. Nothing is kept on disk. Sign-ins stay in the memory of the container, so that he does not sign in every few minutes.
- The model receives the text of the pages, what you wrote about yourself, your lessons and the mission's steps. It does not receive the account password, which is encrypted in the database, or your project notes.
- Each step is one model call. Each mission has a limit for steps and for cost. The cost limit cannot count models without a price, including subscriptions.

### Websites and his mailbox

- **Websites.** `/admin/browser/` lists them. Permissions, routines and watched pages belong to one site, so a new site starts with none and everything he sends there waits for you. When there are several, each screen asks which one. Removing a site, or changing its account, ends what you allowed there.
- **Addresses.** A site needs HTTPS and a public name. A name that ends in `.test` is a practice site on your computer, and `PRACTICE` in `compose.yaml` says where each one runs. If a site signs in at another address, add that too, and only if you trust it with the password.
- **Sign-in codes.** When a site asks for a code, the mission stops and asks you for it. The code goes from the page to the browser. It is encrypted on the way, deleted when it is used, and never reaches a model. The sign-in then lasts until the site ends it or the browser container restarts.
- **Sites that send by script.** When a button sends data by script, the browser holds the request and shows you its contents. After you approve, exactly that request goes out. If the page gives up waiting, nothing is sent and he asks again.
- **What does not work.** Captchas, and data that he cannot show you first, such as a file or a web socket message sent by script. The browser drops it and he tells you.
- **His mailbox.** Give him an address of his own, not yours, and let the sites write there. He reads new mail over IMAP with TLS, and never marks, moves or sends anything. Links and likely codes are removed, then a model reads the sender, the subject and the start of the text. If something needs work, he opens the site itself to find it. The mailbox needs a password for IMAP, which some providers call an app password. Providers that only allow OAuth do not work.
- Before you add a real site, check its terms on automation and accounts. Many forbid it and close the account.

### Files, permissions and routines

- **Files.** He reads the text files that a client attaches, writes his own, such as a cleaned CSV or a report, and attaches them to the delivery. You read them on the approval screen before they go, and each mission keeps them under **شغله**. He writes text only. He cannot make images or Office files.
- **Running code.** He can run the `.py` and `.js` files that he wrote, such as tests for his own work, in the `runner` container. It has only the standard library of Python and Node, no internet and no secrets, and it starts afresh after each program, which has 20 seconds. You see what it printed in his steps.
- **Review.** Before a form with files is offered or sent, the same model checks them in a separate request against the client's request, without seeing his own conclusions. He corrects what it finds, twice at most. Then you see what is left on the approval screen. A permission never sends a delivery that failed this check or was not checked. It costs one more model call for each delivery, and it can miss mistakes.
- **Permissions.** On an approval, tick **متسألنيش تاني** to let him press that button on that kind of page by himself from now on, up to a daily limit. **الصلاحيات** lists each one with what it sent, and takes it back. The prices, times and dates that you saw become its limits, by field and unit. Anything outside them waits for you, and you can widen them there. Numbers inside the text of a message are not checked. Sending, accepting and delivering are separate permissions. Give them in the practice site freely, and think twice anywhere else, because you no longer read the text before it goes.
- **Routines.** Under **المواعيد**, write a goal and how often to start it, for example checking messages every three hours. Each run is a normal mission with the same limits and permissions, and uses the model like one. A goal that you add while he works waits in line.
- **Watching.** Under **المتابعة** he keeps an eye on pages of his sites, and on his mailbox, and notices what is new, whatever it is. Nothing in the code knows what a message or an offer looks like.
  - Press **خليه يستكشف الموقع ويقترح**. He looks around without sending anything and suggests pages, and you choose which to watch. You can also add one yourself. During his own work he can follow a page until an answer arrives, and stops by himself.
  - Every minute, or as often as you choose, plain code compares each page with the last time. Only a new line goes to a model, which ignores it, tells you, or starts a mission with the usual permissions. A small model is enough, and you can choose one just for this.
  - Correct a decision with one click, and it becomes a rule for the next time. Text on a page never counts as an instruction, and he starts at most 20 missions a day this way.
  - Watching pauses while a mission is at work, and goes on while one waits for you. Only fingerprints of the lines are stored, not the text. Nasaq and your computer must be running.
- **Notices.** **نبّهني لما يحتاجني**, under your name, asks the browser to tell you when he needs you, finishes or noticed something. It works while the page is open in a tab.

## Backups

The `backup` service saves both databases into `.local/backups` once a day, reads each file back to check it, and keeps the newest 14 of each. It starts with `start.ps1`. `docker compose logs backup` shows the last runs.

A backup on the same disk does not survive the disk. Save both now and copy them to another disk, and copy the four keys that open them to a different place:

```powershell
.\backup.ps1 -To E:\nasaq -Keys F:\nasaq-keys
```

The keys are `provider_key`, `auth_secret_key`, `auth_salt` and `auth_client`. Without them nobody can sign in, and the saved passwords and API keys cannot be read. They do not change, so copy them once.

To restore, stop what writes to the databases, then load both files of the same day:

```powershell
docker compose stop web worker auth
docker compose exec backup sh -c 'PGPASSWORD=$(cat /run/secrets/db_root) pg_restore -h db -U postgres -d nasaq --clean --if-exists --exit-on-error /backups/auto-nasaq-YYYYMMDD.dump'
docker compose exec backup sh -c 'PGPASSWORD=$(cat /run/secrets/auth_db) pg_restore -h auth-db -U idenplane -d idenplane --clean --if-exists --exit-on-error /backups/auto-auth-YYYYMMDD.dump'
.\start.ps1
docker compose exec backup sh /backup.sh now
```

This replaces everything written since that backup. The last line saves the restored data in place of what was saved before it.

On a new computer, put the four keys in `.local` and the two files in `.local/backups`, then run `.\start.ps1` before these steps. The owner's password is the one from the old computer.

## Running on a server

`compose.production.yaml` adds HTTPS and two public names, one for the app and one for the sign-in. It needs a Linux server with Docker, both names pointing to it, and ports 80 and 443 open. [Caddy](https://caddyserver.com/docs/automatic-https) gets the certificates.

Create `.env` beside `compose.yaml`:

```dotenv
COMPOSE_FILE=compose.yaml:compose.production.yaml
NASAQ_HOST=nasaq.example.com
NASAQ_AUTH_HOST=auth.example.com
```

Then run:

```bash
python3 ops/setup_secrets.py
python3 ops/models.py
docker compose up -d --build --wait
```

- Set the names before the first start. The sign-in service reads its file once, for an empty database.
- Only API keys work here. Subscriptions are for development, and the app refuses to start with one enabled. Each model needs its prices.
- The browser works there too, without practice sites. It needs about 1 GB of memory.
- The Idenplane console is not public. Its API answers on the server itself at `127.0.0.1:18082`, which you can reach through an SSH tunnel.
- This was tested on one computer with a local certificate, not yet on a public server.

### Moving from your computer to the server

Make `.env` and run the two Python scripts as above, but do not start it yet. On your computer, pause him and make a backup with `.\backup.ps1 -To <folder>`. Then copy two files to the server:

- `.local/provider_key`, over the new one. It opens the saved passwords and API keys.
- The newest `nasaq` file from `.local/backups`, as `.local/backups/move.dump`.

```bash
docker compose build
docker compose up -d --wait db
docker compose exec -T db pg_restore -U postgres -d nasaq --clean --if-exists --exit-on-error < .local/backups/move.dump
docker compose run --rm init sh -c "python manage.py migrate --noinput && python manage.py moved"
docker compose up -d --wait
```

`moved` turns off the subscriptions, local models and practice sites, which a server cannot use. Add an API key in the settings and choose its model for each job.

The sign-in starts fresh, because it belongs to its address: sign in as `owner` with the server's own `.local/owner_password`. Do not copy the `auth` backup. Stop him on your computer first, or both copies will do the same work.

## Licence

No licence has been chosen yet, so all rights are reserved. The code is public to read. The libraries, fonts and models keep their own licences.

## Implementation and assets

- `client/` contains the 3D rig, microphone and playback code. The web image uses the bundles `figure.js`, `room.js` and `look.js` in `desk/static/`. After changing JavaScript run `npm ci`, `npm run build`, then `.\start.ps1`. The figures are from [Microsoft Rocketbox](https://github.com/microsoft/Microsoft-Rocketbox/tree/0943055db6ec570bcef9f2c8b41c9e5467c808f9), rendered with [Three.js](https://github.com/mrdoob/three.js). MIT notices are in `desk/static/avatar/`.
- [MediaPipe Tasks Vision](https://www.npmjs.com/package/@mediapipe/tasks-vision) finds the face in a photo inside the browser. Its files and Apache 2.0 licence are in `desk/static/face/`. The library reports usage metrics to Google by default. `nasaq/middleware.py` sends a content security policy that lets pages connect only to this app, which blocks those reports.
- `ops/models.py` verifies the downloads. [Multilingual Whisper base](https://huggingface.co/ggerganov/whisper.cpp) runs through [pywhispercpp](https://github.com/absadiki/pywhispercpp) in the web process. The app processes audio in memory. The text of completed exchanges stays in PostgreSQL.
- `desk/studio.py` handles authenticated requests. `desk/commands.py` recognizes explicit requests. `desk/conversation.py` checks permissions and writes completed exchanges, notes and drafts. `desk/inference.py` picks the model and its fallback, and uses up to 12 recent exchanges since a note was last retired (four for a local model) and the notes that `desk/memory.py` selects. The page restores 40 exchanges. Retiring a note does not erase historical records. Keep sensitive data out of this single-owner development instance.

## مساحة العمل المحلية

نسخة لمشغّل واحد من [المخطط التقني](digital-human-technical-blueprint.md). يستخدم الاستوديو الموديل الذي يختاره المالك من الإعدادات، «الموديلات». تُرسَل الرسالة أو نص التسجيل وسياق المحادثة إلى هذا الموديل. تبقى مشاركة ملاحظات المشروع معطلة افتراضيًا. تستخدم طلبات لوحة العمل العربية قوالب محلية للتوثيق واختبارات القبول.

## التشغيل في Windows

المتطلبات هي Docker مع حاويات Linux وCompose، و`uv` أو Python 3.12. يحتاج البناء الأول إلى الإنترنت لتنزيل الصور والحزم. نفّذ من PowerShell في مجلد المشروع.

```powershell
.\start.ps1
Get-Content -Raw .\.local\owner_password
```

افتح [مساحة العمل](http://127.0.0.1:18080/) واضغط «دخول»، ثم ادخل باسم `owner` وكلمة المرور. تُنشأ بيانات الدخول عند التهيئة الأولى. لا تشارك محتويات `.local` أو تضعها في Git. لا تعدّل الملفات يدويًا لتغيير كلمات المرور، فالحسابات القائمة لا تُعاد تهيئتها عند التشغيل. غيّر كلمة المرور من «حسابك» أعلى الصفحة، وعندها تتوقف كلمة المرور الأولية عن العمل.

للتشغيل على Linux من مجلد المشروع استخدم الأوامر التالية.

```bash
python3 ops/setup_secrets.py
python3 ops/models.py
docker compose build web browser
docker compose up -d --no-build --wait web worker browser backup
```

## تجربة قصيرة

1. افتح «شغله»، ثم «المشاريع والملاحظات» وأضف مشروعًا باسم «تجربة التثبيت».
2. أضف معلومة «بيئة الاختبار Ubuntu» واربطها بمصدر «مواصفات التجربة».
3. من «شغله»، «المسودات» اختر «طلب جديد» ثم «توثيق البرمجيات»، واستخدم المرجع `demo-01` والوصف «أحتاج خطوات تثبيت حزمة واختبار نجاحها».
4. يراجع العامل الطابور كل ثلاث ثوانٍ عند الخمول. تظهر المسودة ومراجعها في صفحة الطلب. افتح «تحرير المسودة» واحفظ تعديلًا قبل اعتماده.
5. أضف معلومة جديدة من صفحة المشروع قبل قبول المسودة. يمنع التطبيق اعتماد النسخة القديمة ويتيح إعداد نسخة جديدة. احفظ أي تعديلات مهمة قبل إعادة الإعداد. تُعاد كتابة مسودات الاستوديو بموديل المسودات المختار حاليًا. تستخدم طلبات لوحة العمل القالب المحلي.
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

زر إيقاف العامل في اللوحة يحفظ التوقف في القاعدة بين مرات التشغيل. أزرار التحكم لا تلغي العمل المنتهي. يبقى سجل المشاريع والنسخ في حجم PostgreSQL المسمى `nasaq_database`. تجنّب حذف الأحجام. تحفظ خدمة `backup` نسخة يومية من القاعدتين في `.local/backups` وتُبقي آخر 14. انسخها بعيدًا عن الجهاز، واحفظ المفاتيح في مكان آخر. خطوات الاسترجاع في [Backups](#backups)، والتشغيل على سيرفر في [Running on a server](#running-on-a-server). لا تنشر نسخة التطوير على الإنترنت. عنوان الاستماع مقيد بـ `127.0.0.1`، ولا يفتح عامل المسودات أي منفذ، لكنه يتصل بالإنترنت ليستخدم موديل المسودات.

### تسجيل الدخول عبر Idenplane

لا يحفظ نَسَق كلمات مرور. يشغّل `compose.yaml` نسخة [Idenplane](https://idenplane.com) 1.9.0 على جهازك بقاعدة بيانات منفصلة، ويقرأ `ops/idenplane.json` مرة واحدة عند أول تشغيل لإنشاء الـ realm والمستخدم `owner`.

- **حسابك** على `http://auth.localhost:18082/realms/nasaq/account`، ومنه تغيّر كلمة المرور وتفعّل التحقق بخطوتين وتنهي جلسات الأجهزة.
- **لوحة إدارة Idenplane** على `http://auth.localhost:18082/console`. اسم المستخدم `admin` وكلمة المرور في `.local/auth_admin_password`. تطلب تفعيل التحقق بخطوتين عند أول دخول.
- يدخل نَسَق شخص واحد فقط: أول حساب له الدور `nasaq-owner` يُربط بالمالك، ويُفحص الدور عند كل دخول. التسجيل الذاتي مغلق.
- لربط المالك بحساب آخر، احذف الربط القديم ثم أعطِ الحساب الجديد الدور وادخل به:
  `docker compose exec web python manage.py shell -c "from idenplane.integrations.django.models import Identity; Identity.objects.all().delete()"`
- شكل صفحات الدخول في `ops/theme/`. النسخ المثبتة قبله تختاره من لوحة Idenplane: إعدادات الـ realm، ثم Login theme وAccount theme، القيمة `nasaq`.
- سحب الدور لا ينهي جلسة مفتوحة. أنهِها من لوحة Idenplane أيضًا.
- لا يوجد خادم بريد، فلا يظهر رابط «نسيت كلمة المرور». أعد تعيين كلمة المرور من لوحة الإدارة.
- العنوان يعمل بـ HTTP لأنه مقيد بالجهاز. يرفض نَسَق هذا في الإنتاج.
- استرجاع نسخة احتياطية يحتاج قاعدة `auth-db` مع الملفات `.local/auth_secret_key` و`.local/auth_salt` و`.local/auth_client`. دون الأولين لا تُقرأ الأسرار المخزنة فيها، ودون الثالث لا يعمل الدخول.

### البروفايدرز والبيئة

من الإعدادات، «الموديلات» على `/admin/` تضيف Anthropic أو أي خدمة متوافقة مع OpenAI، أو اشتراكك في Claude أو ChatGPT أثناء التطوير، وتحفظ المفتاح إن لزم، وتجلب موديلاتها وتختبرها وتضبط أسعارها، ثم تفعّلها أو تعطّلها. ومن «الموديل المستخدم» تختار موديل المحادثة وموديل المسودات والبديل لكل منهما. يسري الاختيار من الرسالة التالية.

- تطلب شاشات الإضافة والتعديل تسجيل دخول لم يمر عليه 10 دقائق، وإلا أعادتك إلى Idenplane.
- اختبار الموديل نداء حقيقي قد يحاسبك عليه البروفايدر. تعرض صفحة «الاستهلاك» رموز كل نداء وتكلفته دون نصه.
- لكل بروفايدر حد صرف شهري. قبل كل نداء يحجز التطبيق أقصى تكلفة ممكنة، ويرفض النداء إذا كانت ستتجاوز الحد، ثم يسجل التكلفة الفعلية. إذا ضاع الرد يبقى الحجز محسوبًا.
- الحد يحتاج إلى سعر الإدخال والإخراج. دونهما يعمل الموديل في التطوير بلا حد، ويُرفض في الإنتاج. الأسعار من إدخالك، فاضبط حدًا في حساب البروفايدر أيضًا.
- البروفايدر لا يُحذف حفاظًا على سجل النشاط. عطّله أو احذف مفتاحه.
- يحدد `NASAQ_ENV` البيئة بقيمة `development` أو `production`. **غيابه يعني الإنتاج.** يضبطه `compose.yaml` على التطوير لأنه مقيد بالجهاز المحلي.
- في الإنتاج لا يبدأ التطبيق إذا كان فيه بروفايدر مفعّل يعمل باشتراك أو بعنوان محلي.
- تُشفّر المفاتيح بالملف `.local/provider_key` الذي ينشئه `start.ps1`. **ضياعه يعني إعادة إدخال كل المفاتيح.** احتفظ بنسخة منه بعيدًا عن نسخة القاعدة.
- تغيير عنوان البروفايدر يحذف مفتاحه ويعطّله، حتى لا يُرسل المفتاح إلى جهة أخرى.

### الفريق

من صفحة «الفريق» على `/admin/agents/` تعرّف الـ Agents. لكل Agent اسم ودور وتعليمات وموديل وبديل اختياري. وتختار هناك موديل الـ Orchestrator وحدود الطلب الواحد. يأتي التطبيق بثلاثة Agents معطّلين: الكاتب والمختبِر والناقد.

- عند تفعيل الـ Orchestrator يستقبل رسائل الشات. يرد بنفسه على البسيط، ويقسم الطلب الكبير إلى خطوات ينفذها `worker` في الخلفية، ثم يجمع النتائج في مسودة تنتظر مراجعتك.
- تعطيله يعيد الشات إلى موديل المحادثة، ويوقف أي عمل جارٍ قبل الخطوة التالية.
- لكل طلب حد للخطوات وللتكلفة و10 دقائق. حد التكلفة لا يشمل الموديلات التي ليس لها سعر، ومنها الاشتراكات.
- يعرض الاستوديو خطوات الفريق أثناء العمل. وصفحة الطلب تعرض مهمة كل Agent ونتيجته، ومنهما تلغي العمل أو تكمله بعد توقف. إذا توقف `worker` أثناء نداء لا يكرره وحده.
- لا يملك أي Agent أدوات. يكتب نصًا فقط.
- لا يعمل مع الـ Orchestrator إلا Agent بصلاحيته نفسها: المحلي مع المحلي، والخارجي مع الخارجي. وإذا كان الـ Orchestrator يرى الملاحظات، فيجب أن يكون بروفايدر الـ Agent مسموحًا له بها.
- التجربة نداء حقيقي يُحسب في الاستهلاك، ولا يُحفظ نصها.

### الشغل في المتصفح

لنَسَق متصفح خاص به يشتغل على المواقع التي تضيفها، وله حساب خاص على كل موقع. ابدأ بموقع التدريب.

1. شغّل الـ simulator، وهو برنامج منفصل على `http://127.0.0.1:8200`.
2. من `/admin/browser/` أضف الموقع بعنوان `http://simulator.test` وصفحة الدخول `/login/` وحسابه عليه. ثم اختر الموديل، واكتب مهاراتك وأسعارك ووقتك، وفعّل المتصفح.
3. من الصفحة الرئيسية اكتب الهدف وتابع كل خطوة مع صورة الصفحة.

- يقرأ ويفتح الروابط ويكتب في الخانات وحده. أي زر يرسل نموذجًا يغيّر بيانات ينتظر موافقتك إلا ما سمحت به، وترى ما سيُرسل بالضبط. إذا تغيّرت الصفحة قبل الإرسال لا يُرسل شيء، ويطلب موافقتك من جديد.
- عندما تصحح له أو تجيب عن سؤال، علّم على «افتكرها للمرات الجاية» لتحفظ درسًا، واكتبه كقاعدة عامة. يصل إلى المهام التالية، وتشيله من «شغله».
- المتصفح هو Chromium في حاوية `browser` منفصلة عن متصفحك وحساباتك وملفاتك. كل جلسة لا تعرف إلا عنوان موقعها، وتُسقط أي طلب يغيّر بيانات لم توافق عليه. لا يُحفظ شيء على القرص.
- يصل إلى الموديل نص الصفحات وما كتبته عن نفسك والدروس وخطوات المهمة. لا تصل إليه كلمة مرور الموقع، وهي مشفّرة في القاعدة، ولا ملاحظات المشاريع.
- كل خطوة نداء واحد للموديل. لكل مهمة حد للخطوات وللتكلفة، ولا يحسب حد التكلفة الموديلات التي ليس لها سعر، ومنها الاشتراكات.
- **الملفات:** يقرأ ملفات العميل النصية، ويكتب ملفات التسليم ويرفقها. تراها قبل الإرسال، وتبقى في صفحة المهمة. لا يشغّل كودًا ولا يعمل صورًا أو ملفات Office.
- **الصلاحيات:** علّم على «متسألنيش تاني» وقت الموافقة ليضغط هذا الزر وحده بعد ذلك، بحد يومي. تراجعها وتسحبها من «الصلاحيات». لا ترى النص قبل إرساله بعدها، فلا تعطها إلا لما تثق فيه.
- **الأعطال المؤقتة:** إذا وقع الموقع أو الاتصال أو خدمة الموديل ينتظر ويجرب وحده، حتى نحو تسع ساعات، وينبهك إذا طالت. الإرسال الذي لم يتأكد منه لا يكرره قبل أن يراجع الموقع.
- **المواعيد:** هدف يبدأه وحده كل مدة تختارها، بنفس حدود أي مهمة. الموعد الذي فات والبرنامج مغلق يبدأ مرة واحدة عند تشغيله. وما تضيفه أثناء شغله ينتظر دوره.
- **التنبيهات:** «نبّهني لما يحتاجني» تحت اسمك ينبهك عندما يحتاجك أو يخلص، ما دامت الصفحة مفتوحة.
- **المواقع:** الصلاحيات والمواعيد والمتابعة تخص موقعًا واحدًا، فالموقع الجديد يبدأ دون أي صلاحية. إذا طلب الموقع كودًا عند الدخول يسألك عنه، ولا يصل الكود إلى الموديل. وإذا كان الموقع يرسل بسكريبت ترى المحتوى قبل إرساله. لا يتخطى الكابتشا.
- **الإيميل:** أعطه إيميلًا خاصًا به لتصله إشعارات المواقع. يقرأ الجديد فقط، وتُحذف اللينكات والأكواد المحتملة قبل أن يراه الموديل، ثم يفتح الموقع نفسه ليتصرف.
- قبل إضافة موقع حقيقي راجع شروطه بشأن الأتمتة. مواقع كثيرة تمنعها وتغلق الحساب.

### الشخصية

من صفحة «الشخصية» على `/admin/persona/` تحدد الاسم والتخصص والأسلوب والتعليمات والتحية. تجرّبها برسالة واحدة قبل النشر، ويستخدمها الرد التالي بعده.

- كل نشر نسخة جديدة لا تُعدّل. يمكنك نشر أي نسخة سابقة من جديد.
- النص غير المنشور لا يُحفظ عند مغادرة الصفحة.
- بعد الشخصية تأتي قواعد ثابتة، منها ألا يدّعي أنه إنسان أو أنه نفّذ شيئًا. هذه تعليمات للموديل وليست ضمانًا. الضمان أنه بلا أدوات، وأن المسودات تنتظر مراجعتك.
- تفهم أوامر الشات الاسم الجديد، مثل «يا سارة افتكري». ويبقى اسم التطبيق نَسَق.
- الـ Agents لا يستخدمون الشخصية، فلكل منهم تعليماته.

### الاختبارات

```powershell
.\start.ps1 -Test
uvx ruff check .
uvx ruff format --check .
docker compose exec web python manage.py makemigrations --check --dry-run
```

المتصفح له اختباراته بمتصفح Chromium حقيقي على صفحات صغيرة، وكل منها يسجّل الدخول بطريقة مختلفة:

```bash
docker build -t nasaq-browser:test ops/browser
docker run --rm --init --network none --tmpfs /tmp -v "$PWD/ops/browser/test_server.py:/app/test_server.py:ro" nasaq-browser:test python test_server.py
docker build -t nasaq-runner:test ops/runner
docker run --rm --init --network none --read-only --tmpfs /tmp -v "$PWD/ops/runner/test_server.py:/app/test_server.py:ro" nasaq-runner:test python test_server.py
```

يشغّل GitHub هذه الفحوص كلها على كل Pull Request (`.github/workflows/tests.yml`)، ومعها مقارنة ملفات JavaScript المبنية بمصدرها. يستخدم الاختبار قاعدة PostgreSQL مؤقتة منفصلة على شبكة اختبار. يشمل التزامن وعزل ذاكرة المشاريع وحماية المراجعة القديمة وفشل التوليد واستعادة المسار بعد الإيقاف، مع اختبار للواجهات عبر عميل Django. الاختبارات الآلية لا تقيس جودة الصياغة أو جدواها التجارية.

### خريطة الشيفرة

| المسار | المسؤولية |
|---|---|
| `desk/identity.py` | نسخ الشخصية ونشرها، والقواعد الثابتة التي تلي نصها |
| `desk/commands.py` | تمييز أوامر المالك الصريحة بالعربية والإنجليزية |
| `desk/agent.py` | توليد النص بخطوات محددة دون تشغيل أي مدخل كتعليمات |
| `desk/models.py` و`desk/migrations/` | بنية البيانات وقيود التفرد وترقيات المخطط |
| `desk/services.py` | قفل الطلبات، إدارة الذاكرة والإصدارات، القرار وسجل الأحداث في معاملات ذرية |
| `desk/memory.py` | اختيار الملاحظات التي تصل إلى كل موديل، والبحث فيها |
| `desk/suggestions.py` | قراءة رسائل المالك الجديدة واقتراح ملاحظات تنتظر موافقته |
| `desk/management/commands/` | تهيئة المالك وأمر العامل |
| `desk/providers.py` و`desk/vault.py` | إعدادات البروفايدرز وقاعدة البيئة وتشفير المفاتيح |
| `desk/adapters.py` و`desk/gateway.py` | الاتصال بالبروفايدرز وتوحيد الردود والأخطاء وتسجيل الاستهلاك |
| `desk/markup.py` | تنسيق نص الموديلات دون HTML أو روابط أو صور فعالة |
| `desk/delegation.py` | تخطيط الطلب وتنفيذ خطواته وجمع نتائجها |
| `desk/work.py` و`desk_*.html` و`app.js` | الصفحة الواحدة: الحالة الحية وقرارات المالك واللوحة الجانبية |
| `desk/missions.py` | خطوات المهمة في المتصفح والموافقات والدروس |
| `desk/files.py` | ملفات المهمة: المسموح منها، وما كتبه وما جاءه وما سُلّم |
| `desk/permits.py` و`desk/routines.py` | الأزرار المسموح له بها وحدّها اليومي، والمهام التي تبدأ في موعدها |
| `desk/watching.py` | متابعة الصفحات: المقارنة دون موديل، وفهم الجديد، والتبليغ أو بدء مهمة |
| `desk/sites.py` و`desk/inbox.py` | المواقع وحساباته عليها، وقراءة الإيميل الخاص به |
| `desk/browser.py` و`ops/browser/` | الاتصال بالمتصفح، وحاويته المعزولة وقواعد منع الإرسال |
| `desk/team.py` | الـ Agents وإعدادات الـ Orchestrator وقاعدة الخصوصية بينهم |
| `desk/usage.py` | حجز التكلفة وحد الصرف الشهري وملخص الاستهلاك |
| `desk/inference.py` | اختيار الموديل والبديل وما يصل إليهما من السياق، وتحويل الصوت إلى نص |
| `desk/portal.py` | شاشات البروفايدرز والموديلات والفريق والشخصية وتأكيد الباسورد |
| `desk/forms.py` و`desk/views.py` | التحقق من المدخلات ومسارات الويب |
| `desk/templates/` و`desk/static/` | واجهة عربية بموارد محلية، مع ترخيص الخطوط في `plex-license.txt` و`alexandria-license.txt` |
| `desk/looks.py` و`desk/appearance.py` | الأشكال الجاهزة وعمل الشكل من الصورة |
| `ops/bridge.py` | تشغيل Claude Code وCodex على الجهاز للرد من الاشتراك، في التطوير فقط |
| `ops/backup.sh` | النسخ اليومية وفحصها |
| `compose.production.yaml` و`ops/Caddyfile` | التشغيل على سيرفر بـ HTTPS |
| `ops/theme/` | شكل صفحات الدخول في Idenplane |
| `nasaq/` و`ops/` | الإعدادات وأسرار الخدمات وتهيئة PostgreSQL |

بعد تحديث `requirements.in` أعد توليد ملف الاعتمادات المثبّتة بالبصمات ثم أعد الاختبارات والبناء.

```powershell
uv pip compile requirements.in --universal --python-version 3.12 --generate-hashes -o requirements.txt
.\start.ps1 -Test
.\start.ps1
```

## حدود الإصدار

- تُرسل كل ملاحظات المشروع والملاحظات العامة ما دامت ضمن 16 كيلوبايت (2.2 للموديل المحلي). إذا زادت تصل المثبّتة، ثم الأقرب لكلمات الرسالة، ثم الأحدث. البحث بتشابه الحروف، فلا يعرف المرادفات. تثبيت الملاحظة المهمة يضمن وصولها ما دامت المثبّتة تتسع.
- الاستبعاد والتعديل يمنعان استخدام النص القديم لاحقًا ويُبقيان النسخ الماضية للمراجعة. أي تغيير في ملاحظة يلزم إعادة إعداد المسودات المنتظرة، وتغيير ملاحظة عامة يشمل كل المشاريع.
- تغيير اسم الشخصية يغيّر الإفصاح، فيُرفض اعتماد المسودات السابقة حتى يُعاد إعدادها. تغيير الأسلوب لا يوقفها. تحتفظ كل مسودة بنص الإفصاح وقت إنشائها.
- المالك هو المستخدم الوحيد. يستطيع مسؤول القاعدة تعديل سجل النشاط المحلي. يتطلب دعم عدة مالكين آلية إضافية لعزل بياناتهم.
- ينشئ العامل القوالب القصيرة داخل معاملة. يستدعي الاستوديو الموديل قبل المعاملة، ثم يتحقق من إصدار الذاكرة وحالة الإيقاف قبل حفظ المسودة. راجع الأقسام 10 و11 و15 من [التقرير التفاعلي](digital-human-technical-blueprint.html).
