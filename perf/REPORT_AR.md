# تقرير تسريع إدراك (29 كانون الأول 2026)

الشغل كله على الفرع `perf/optimization` على هالجهاز بس. ما انرفع إشي ولا انتشر إشي.
الأرقام انقاست على كمبيوترك، مش على الموقع الحي. المهم الفرق بين قبل وبعد، مش الرقم نفسه.

## كل صفحة، قبل وبعد

موبايل على نت بطيء (محاكاة)، إلا المكتوب جنبها كمبيوتر. كل رقم هو الوسط من خمس مرات.

| الصفحة | ظهور المحتوى (ms) | الفرق | حجم التنزيل (KB) | الفرق | قفز الصفحة |
|---|---:|---:|---:|---:|---:|
| `/ar` | 1490 → 1221 | -18% | 881 → 783 | -11% | 0.000 → 0.000 |
| `/en` | 1347 → 1210 | -10% | 835 → 737 | -12% | 0.000 → 0.000 |
| `/ar/login` | 5644 → 5311 | -6% | 825 → 742 | -10% | 0.005 → 0.005 |
| `/ar/pricing` | 1067 → 1072 | +0% | 832 → 734 | -12% | 0.000 → 0.000 |
| `/ar/app` | 1062 → 1060 | +0% | 976 → 711 | -27% | 0.000 → 0.000 |
| `/ar/app/dashboard` | 7300 → 7377 | +1% | 957 → 906 | -5% | 0.078 → 0.014 |
| `/ar/app/sales` | 6431 → 6207 | -3% | 753 → 701 | -7% | 0.013 → 0.013 |
| `/ar/app/products` | 6578 → 6428 | -2% | 764 → 712 | -7% | 0.009 → 0.009 |
| `/ar/health-check` | 1060 → 1068 | +1% | 829 → 731 | -12% | 0.001 → 0.001 |
| `/ar/app/customers` | 6391 → 6499 | +2% | 747 → 695 | -7% | 0.012 → 0.012 |
| `/ar/app/insights` | 6488 → 6490 | +0% | 759 → 708 | -7% | 0.603 → 0.016 |
| `/ar/app/reports` | 6482 → 6346 | -2% | 732 → 680 | -7% | 0.000 → 0.000 |
| `/ar/app/data` | 6684 → 6373 | -5% | 757 → 705 | -7% | 0.000 → 0.000 |
| `/ar/app/suppliers` | 6459 → 6317 | -2% | 730 → 678 | -7% | 0.000 → 0.000 |
| `/ar/app/reorder` | 7110 → 6957 | -2% | 841 → 789 | -6% | 0.000 → 0.000 |
| `/ar/app/settings` | 6360 → 6212 | -2% | 768 → 716 | -7% | 0.000 → 0.000 |
| `/ar` (كمبيوتر) | 433 → 389 | -10% | 901 → 855 | -5% | 0.000 → 0.000 |
| `/ar/app/dashboard` (كمبيوتر) | 1495 → 1523 | +2% | 1177 → 1082 | -8% | 0.029 → 0.012 |
| `/ar/app/sales` (كمبيوتر) | 1304 → 1287 | -1% | 1174 → 865 | -26% | 0.007 → 0.007 |
| `/ar/app/insights` (كمبيوتر) | 1319 → 1233 | -7% | 1166 → 858 | -26% | 0.555 → 0.002 |
## كل طلب من السيرفر، قبل وبعد

أول فتحة، بدون ذاكرة مؤقتة. النسخة الحية والجديدة اشتغلوا مع بعض وانسألوا بالدور.

| الطلب | قبل (ms) | بعد (ms) | الفرق |
|---|---:|---:|---:|
| `/me` | 5 | 4 | نفس الإشي |
| `/org` | 7 | 5 | نفس الإشي |
| `/team` | 5 | 5 | نفس الإشي |
| `/notifications` | 5 | 5 | نفس الإشي |
| `/audit` | 6 | 6 | نفس الإشي |
| `/goals` | 6 | 6 | نفس الإشي |
| `/alerts` | 5 | 5 | نفس الإشي |
| `/compliance` | 143 | 129 | -5% |
| `/insights/dashboard?days=30` | 240 | 128 | -50% |
| `/insights/dashboard?start=2025-12-28&end=2026-12-27` | 1679 | 711 | -58% |
| `/insights/leaks` | 214 | 217 | نفس الإشي |
| `/insights/forecast` | 642 | 479 | -27% |
| `/insights/reorder` | 83 | 83 | نفس الإشي |
| `/insights/customers` | 161 | 157 | نفس الإشي |
| `/ws/sales?limit=25` | 12 | 13 | نفس الإشي |
| `/ws/sales?q=SWF-2024&limit=25` | 173 | 171 | نفس الإشي |
| `/ws/sales?offset=100000&limit=25` | 435 | 442 | نفس الإشي |
| `/ws/products?limit=25` | 134 | 134 | نفس الإشي |
| `/ws/customers?limit=25` | 161 | 160 | نفس الإشي |
| `/ws/suppliers` | 9 | 9 | نفس الإشي |
| `/ws/employees` | 49 | 50 | نفس الإشي |
| `/ws/branches` | 185 | 146 | -23% |
| `/ws/purchases` | 25 | 24 | نفس الإشي |
| `/ws/sales/{id}` | 6 | 7 | نفس الإشي |
| `/ws/products/{id}` | 105 | 97 | نفس الإشي |
| `/ws/customers/{id}` | 159 | 161 | نفس الإشي |
| `/ws/suppliers/{id}` | 7 | 8 | نفس الإشي |
| `/data/uploads/{id}` | 112 | 108 | نفس الإشي |
| `/data/runs/{id}` | 11 | 11 | نفس الإشي |
| `/data/runs/{id}/grid` | 202 | 110 | -45% |
| `/data/runs/{id}/grid?offset=500` | 194 | 108 | -44% |
| `/data/uploads` | 6 | 6 | نفس الإشي |
| `/data/rules` | 5 | 5 | نفس الإشي |
| `/integrations/connections` | 5 | 5 | نفس الإشي |
| `/whatsapp/orders` | 9 | 7 | نفس الإشي |
| `/assistant/sessions` | 4 | 4 | نفس الإشي |
| `/reports/catalog` | 6 | 5 | نفس الإشي |
| `/reports/view/business_overview` | 414 | 328 | -9% |
| `/reports/view/sales_performance` | 245 | 187 | -23% |
| `/reports/view/profitability` | 252 | 175 | -29% |
| `/reports/view/inventory` | 195 | 195 | نفس الإشي |
| `/reports/view/customers` | 472 | 471 | نفس الإشي |
| `/reports/view/branch_performance` | 64 | 63 | نفس الإشي |
| `/reports/view/employee_performance` | 59 | 60 | نفس الإشي |
| `/reports/view/suppliers` | 14 | 15 | نفس الإشي |
| `/reports/view/money_leaks` | 227 | 233 | نفس الإشي |
| `/reports/view/sales_channels` | 105 | 112 | نفس الإشي |
| `/reports/export/sales_performance.pdf` | 1906 | 1729 | -8% |
| `/reports/export/sales_performance.xlsx` | 507 | 470 | -7% |
| `/reports/export/inventory.csv` | 227 | 222 | نفس الإشي |
## رفع الملفات

| الحالة | قبل | بعد | الفرق |
|---|---:|---:|---:|
| أطول انتظار للباقين، ملف 100 ميغا | 2,274 ms | 235 ms | -90% |
| أطول انتظار للباقين، ملف 10 ميغا | 708 ms | 140 ms | -80% |
| أطول انتظار للباقين، عشر ملفات 2 ميغا مع بعض | 804 ms | 821 ms | نفس الإشي |

مدة رفع الملف نفسه ما تغيرت.

## معالجة الملفات

| الحالة | قبل | بعد | الفرق |
|---|---:|---:|---:|
| إدخال الملفات التسعة كلها، آخر قياس | 103.0 ث | 77.3 ث | -25% |
| ملف فيه 5,000 صنف مع أكواد | 211 ث | 5.3 ث | -97% |
| تنظيف ملف مبيعات 98,000 سطر | 20.0 ث | 15.7 ث | -21% |
| حفظ 5,000 زبون | 4.4 ث | 1.05 ث | -76% |
| أطول انتظار للباقين وقت تنظيف ملف 21 ميغا | 10,298 ms | 659 ms | -94% |
| أطول انتظار للباقين وست ملفات بالدور | 4,163 ms | 71 ms | -98% |
| أطول انتظار للباقين وقت رسم PDF | 1,415 ms | 87 إلى 193 ms | -86% أو أكثر |
| أطول انتظار للباقين مع ثلاث لوحات سنوية | 1,002 إلى 2,064 ms | 37 ms | -96% أو أكثر |
| تشغيل السيرفر من الصفر | 5.4 ث | 3.3 ث | -39% |

## التعديلات

- `c22a427` Performance phase 0: inventory, first decision and measuring tools
- `dcd4b99` Measuring tools: waiting for a connection, COPY time and an upload benchmark
- `febb7f2` Performance phase 1: baseline of pages, API, uploads and processing
- `da3734d` Performance: record the debate on priorities and the web plan, add the answer comparison tool
- `c364a72` Web: public pages no longer load the sign-in library
- `83e8e9e` Performance: record the decisions for reading, uploads and processing
- `76e0066` Web: the chart library downloads beside the page's data
- `829f465` Web: loading cards take the space the real ones will
- `16e0374` API: JSON columns travel in the database's own binary form
- `060c892` Import: sizes, colours and other details are saved with the sale line
- `fd07514` API: files are read, cleaned and matched beside everybody else's requests
- `4b6e5e1` API: dashboard, forecast and reports read each receipt line once
- `8316649` API: cleaning a long product list no longer compares every pair of names
- `01739e0` API: a PDF or Excel report is drawn beside everybody else's requests
- `0bd7ac6` API: files waiting for another import let go of the database
- `afbb868` API: new customers are saved in one go
- `be1593e` Web: the assistant page loads its formatting code after the page itself
- `a7aed28` Web: only a wide screen downloads the home page animation library
- `cab5b34` Web: the English heading font is half the size
- `3da8afc` API: opening rows of a cleaned file reads only those rows
- `2dc23c0` API: the PDF and Excel libraries load with the first file that needs them
- `3469670` API: heavy pages leave one database connection for everybody else
- `fb09dbd` Performance: record the phase 6 debate and what each change measured
- `31be62e` API: heavy pages keep four connections, a fifth is for everybody else
- `a772ba4` Performance: final results for every page, endpoint and import

التفاصيل والنقاشات مع الناقد: `perf/DECISIONS.md`. القياس الأول: `perf/BASELINE.md`.

## شو ما انعمل وليش

- أول فتحة بعد تسجيل الدخول على موبايل بنت بطيء لسا 6 إلى 7 ثواني. تسريعها بده تغيير بطريقة عمل الصفحات ومخاطرته أعلى.
- رفع الملف على أجزاء بتكمّل بعد الانقطاع: ما في دليل إنه لازم.
- فتح الاتصال بالسيرفر بكير: لازم يتجرب على نسخة تجريبية أول.
- الفهارس اللي جربناها ما أفادت، فما في migration.
- ما انقاس: سرعة Vercel وSupabase الحقيقية، والموبايلات الحقيقية، وملف 200 ميغا كامل.

## بده موافقة

1. رفع الفرع وفتح PR، وبعدها الدمج والنشر.
2. قبل النشر: التأكد كم اتصال بتسمح خطة Supabase، لأن كل سيرفر ممكن يستعمل 5 بدل 4.

## التأكيد

- 1,758 اختبار للسيرفر: 0 فشل، و11 ما اشتغلوا متل قبل. فحوصات الموقع الـ51 والبناء نجحوا.
- 225 جواب من السيرفر نفس النسخة الحية تماماً.
- الملفات التسعة أعطت نفس البيانات، وإدخالهم مرة تانية ما زاد إشي.
