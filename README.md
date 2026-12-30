# DeepECheck

Ιδιωτικός κατάλογος DeepInfra. Μόνο δημόσιο GET `https://api.deepinfra.com/models/list`, χωρίς κλειδί, inference ή αυτόματες αλλαγές στο LiteLLM.

## Τοπικά (Git Bash)

```bash
unset PYTHONPATH PYTHONHOME
uv venv --python 3.13
uv pip install -r requirements.txt pytest playwright
export PATH="$PWD/.venv/Scripts:$PATH"
python -m pytest -q
# Αφού δοθούν WEB_PASSWORD και MCP_TOKEN ως διαφορετικά τυχαία ASCII μυστικά:
DB_PATH=catalog.db python -m uvicorn app:app --host 127.0.0.1 --port 18761 --workers 1
```

Τα tests χρησιμοποιούν Edge στα Windows, αλλού `python -m playwright install chromium`. Τοπικοί προσωρινοί servers και SQLite, χωρίς εξωτερικό κανάλι.

## Λειτουργία μόνο μετά από έγκριση

Δώστε τα δύο μυστικά εκτός Git μέσω περιβάλλοντος ή ιδιωτικού `.env`. `docker compose config -q`, `docker compose up -d --build app`, `docker compose ps`. Μία διεργασία, Python 3.13.12 slim με digest, 127.0.0.1:18761 → 8000. Ποτέ δημόσια πρόσβαση. Για απομακρυσμένη χρήση απαιτείται ξεχωριστά εγκεκριμένο ιδιωτικό HTTPS proxy με περιορισμό πρόσβασης, διατήρηση Authorization και συμβατό upstream Host για το SDK (loopback). Ελέγξτε `/health`, login και φρεσκάδα. Πριν αναβάθμιση `docker compose stop app`, αντίγραφο volume catalog (/data/catalog.db, UID 10001) με προστασία πρόσβασης. Rollback: σταματήστε το app, επαναφέρετε προηγούμενη έκδοση και συμβατό αντίγραφο αν χρειάζεται, επανεκκινήστε με το ίδιο project name. Μην διαγράψετε volume. Ελέγξτε εκκρεμή συμβάντα πριν επαναφορά για πιθανή επανάληψη.

Προαιρετικά HERMES_URL (πλήρες ιδιωτικό HTTPS endpoint) και HERMES_SECRET (raw ή whsec_ με base64). Πριν την ενεργοποίηση επιβεβαιώστε πρόσβαση, αποκλειστικό deliver_only route με πρότυπο που εμφανίζει μόνο το πεδίο message, ιδιωτικό προορισμό, συγχρονισμό ώρας και αποδοχή Standard Webhooks. Δοκιμάστε μία παράδοση στο πραγματικό κανάλι. Υπογραφή HMAC-SHA256 στο id.timestamp.body, σταθερό webhook-id σε retries. 2xx σημαίνει αποδοχή, όχι εγγύηση ανάγνωσης. Η αποφυγή διπλής παράδοσης μετά από χαμένο ACK απαιτεί deduplication στον παραλήπτη. Χωρίς ρύθμιση μόνο τοπικό ιστορικό. Η σύνοψη έως 3000 χαρακτήρες εμφανίζει πρώτα τις αλλαγές φθηνότερου ανά κατηγορία. Αν δεν χωρούν όλες οι εγγραφές, αναγράφεται το πλήθος παραλείψεων και το ID για το πλήρες συμβάν στο Ιστορικό. Το JSON event παραμένει πλήρες. Οι ειδοποιήσεις εκκρεμούν με σειρά ανά μοντέλο, χωρίς να περιμένουν άλλα μοντέλα.

## API

- `GET /health` liveness. Basic `admin` με WEB_PASSWORD για `/`, `/static/*`, `GET /api/state` (models, last, next, stale, pending, review, csrf), `GET /api/history?model=&offset=0` (100 ανά σελίδα), `GET /api/recommend?task=chat&minimum=0`.
- Basic και header `X-CSRF` από state: `POST /api/settings` JSON `{"mix":80,"minutes":60}` (0–100, 5–5256000), `POST /api/refresh`, `POST /api/accept?key=...` μόνο μετά από έλεγχο των ID της συγκεκριμένης λήψης.
- `POST /mcp` Streamable HTTP με Bearer MCP_TOKEN: list_models(query,kind,task,minimum,limit,offset), cheapest_models(kind,task,minimum,limit), compare_models(ids έως 10), price_history(model,limit,offset), recommend_models(task,minimum), get_withdrawn_models(limit,offset), generate_litellm_config(model). Μέχρι 100 εγγραφές ανά σελίδα. Απαντήσεις last (Unix seconds), stale, mix, data. Τιμές ως δεκαδικά strings ή null.

Αυτόματη λήψη ανά 5′, σύνοψη ανά 60′ αρχικά. Πρώτη λήψη σιωπηλή. Απουσία → επανέλεγχος 60s, όχι απόδειξη διακοπής inference. Απώλεια >10% απορρίπτεται μέχρι έλεγχο. Retry 30–300s, ειδοποίηση στην τρίτη αποτυχία. Ιστορικό 365 ημερών, εκκρεμείς παραδόσεις διατηρούνται. Σύγκριση αρχικής/τελικής τιμής με το ίδιο mix και έκπτωση κατά τη στιγμή κάθε λήψης. Οι τιμές μονάδας δεν είναι απαραίτητα συνολικό κόστος εικόνας ή βίντεο. Ελέγξτε ειδικές χρεώσεις.

Προτάσεις με τεκμηριωμένες ετικέτες, όχι από το όνομα. Chat: text-generation με openai χωρίς completion ή ρητό chat. Vision: vision/input-image/ocr, όχι απλώς multimodal. Coding απαιτεί coding. Εναλλακτική υψηλότερου MMLU μόνο για chat όταν υπάρχει κοινή βαθμολογία. Το YAML αφορά επιβεβαιωμένο chat ή embedding και παραπέμπει στο περιβάλλον του LiteLLM. Ελέγξτε πριν την εισαγωγή.

## Χρήση LiteLLM (προαιρετική, ιδιωτική)

Ο δημόσιος κατάλογος και τα επτά εργαλεία MCP λειτουργούν ανεξάρτητα. Μόνο ο συλλέκτης στον Linux host (Python 3.12, stdlib, Docker Compose, πρόσβαση root) διαβάζει το υπάρχον `LITELLM_MASTER_KEY` από `/opt/litellm/.env` για GET στο τοπικό `/v2/model/info` σε σελίδες των 100. Δεν ακολουθεί redirects. Η βάση επιστρέφει μόνο ημερήσια σύνολα μέσω psql στο db, σε συναλλαγή READ ONLY με όριο 30s. Κρατήστε τα aliases και ονόματα μοντέλων απαλλαγμένα από προσωπικά στοιχεία ή μυστικά. Προστατέψτε τα αρχεία κώδικα και τους γονικούς καταλόγους από εγγραφή τρίτων.

Εγκατάσταση με δικαιώματα root από `/opt/deepecheck` πριν την εκκίνηση Compose:

```bash
install -d -o root -g 10001 -m 0750 /opt/deepecheck/reports
install -m 0644 ops/deepecheck-usage.{service,timer} /etc/systemd/system/
systemctl daemon-reload
python3 /opt/deepecheck/ops/export_usage.py
systemctl enable --now deepecheck-usage.timer
```

Ανά 5 λεπτά αντικαθίσταται ατομικά το `reports/usage.json` (root:10001, 0640), όχι σε αποτυχία. Το container βλέπει τον κατάλογο μόνο για ανάγνωση, χωρίς Docker socket ή κλειδί LiteLLM. Έλεγχος με `systemctl status deepecheck-usage.service` και χρόνο τροποποίησης, όχι εκτύπωση περιεχομένου. Διακοπή με `systemctl disable --now deepecheck-usage.timer`.

`GET /api/usage?days=30` μόνο με Basic admin. 7/30/90 ημερολογιακές ημέρες UTC μαζί με σήμερα, αλλιώς 422. JSON:

- `generated` Unix seconds, `stale` μετά από 15 λεπτά ή μελλοντικό ρολόι. Χωρίς αναγνώσιμο στιγμιότυπο: `generated:null`, `stale:true`, κενά `models`, `savings`, χωρίς σύνολα. Η Εξερεύνηση λειτουργεί ανεξάρτητα.
- `total`, `daily` (YYYY-MM-DD), `monthly` (YYYY-MM εντός περιόδου), `providers`: `requests`, `failed`, `incoming`, `outgoing`, `spend` USD, `latency` μέσος ms διαθέσιμων μετρήσεων, `last` UTC. Η βάση αποθηκεύει startTime σε UTC χωρίς ζώνη. Μετράμε εγγραφές inference, μαζί με αποτυχίες και πιθανές επαναλήψεις, όχι μοναδικές συνομιλίες. Η λίστα CALLS και τα ασύγχρονα ισοδύναμα αποκλείουν MCP/admin. Η διατήρηση στη βάση, νέοι τύποι και η ημιτελής σημερινή ημέρα περιορίζουν την κάλυψη. Κενή ημέρα σημαίνει μηδέν παρατηρήσεις.
- `models`: επιπλέον alias, provider, upstream, mode, installed, input/output USD ανά εκατομμύριο από LiteLLM, list_* και delta_* (ρύθμιση μείον DeepInfra όπου γνωστά), projection = spend × 30 / ημέρες. ID πρώτα, χωρίς ID μόνο μοναδική συνεπής αντιστοίχιση. Αλλιώς χωριστό ιστορικό με τον καταγεγραμμένο πάροχο. Το hostname DeepInfra αναγνωρίζεται πίσω από OpenAI. Ο εκδότης στην Εξερεύνηση προκύπτει από το namespace και η οικογένεια από το όνομα.
- `savings`: index στο models, target, base, cost, difference (βάση − εναλλακτικό, USD, δεκαδικά ως συμβολοσειρές). Μόνο πρόσφατα δεδομένα, ενεργά chat DeepInfra ίδιας κατηγορίας με γνωστά όρια, τουλάχιστον ίδιες δηλωμένες δυνατότητες και context, απλές τιμές token χωρίς ειδικές χρεώσεις. Υπολογισμός με τον παρατηρημένο όγκο και τρέχοντα τιμοκατάλογο, όχι cache, συνδρομές ή πραγματικό τιμολόγιο. Άγνωστο `null` ≠ 0. Καμία εγγύηση ποιότητας ή εξοικονόμησης και καμία αλλαγή διαδρομής.

### Έγκριση ονομάτων για το snapshot

Μόνο στον host: `/opt/deepecheck/approved-models.json`, κανονικό αρχείο UTF-8 του root με δικαιώματα `0600` ή `0400`, όχι symlink, εκτός `reports/`, container και Git. Μορφή JSON: πίνακας από τετράδες συμβολοσειρών `[alias, provider, upstream, mode]`, π.χ. `[["demo", "local", "demo-model", "chat"]]`. Η αντιστοίχιση είναι ακριβής μετά την κανονικοποίηση του collector. Το `*` είναι κυριολεκτικό, όχι μοτίβο. Για άγνωστο mode χρησιμοποιήστε `""`.

Για παραγωγή υποψηφίων από τον controller στον host, ως root από `/opt/deepecheck` με `umask 077`, χρησιμοποιήστε την έκφραση Python `[[m[k] for k in FIELDS] for m in inventory(fetch)]` με `from ops.export_usage import FIELDS, inventory, fetch`. Γράψτε το αποτέλεσμα με `json.dump` σε νέο ιδιωτικό αρχείο στο `/root`, όχι σε stdout/logs. Κρατήστε μόνο τις ελεγμένες τετράδες χωρίς προσωπικά δεδομένα, URLs ή κλειδιά. Εγκαταστήστε την ελεγμένη λίστα με `install -o root -g root -m 0600 /root/reviewed.json /opt/deepecheck/approved-models.json` πριν την πρώτη εξαγωγή. Ανανεώστε τυχόν παλαιό snapshot πριν ανοίξετε την εφαρμογή.

Απουσία, λάθος δικαιώματα ή άκυρη μορφή σημαίνουν καμία τοπική έγκριση. Αυτόματη εξαίρεση μόνο για DeepInfra με alias ακριβώς ίσο με δημόσιο upstream ID και συμβατό mode (κενό ή τεκμηριωμένο chat/embedding). Ο συλλέκτης λαμβάνει τον πλήρη δημόσιο κατάλογο μέσω HTTPS χωρίς διαπιστευτήρια ή αποστολή ονομάτων. Χωρίς επιβεβαίωση εμφανίζεται «Μοντέλο Ν», provider `unknown`, κενά upstream/mode. Η αρίθμηση ισχύει μόνο στο τρέχον snapshot. Οι μετρήσεις και οι τιμές διατηρούνται.
