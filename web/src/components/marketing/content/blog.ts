export type Block =
  | { t: "p"; text: string }
  | { t: "h2"; text: string }
  | { t: "ul"; items: string[] }
  | { t: "note"; text: string }
  | { t: "quote"; text: string };

type Article = {
  slug: string;
  date: string;
  minutes: number;
  tag: { en: string; ar: string };
  en: { title: string; dek: string; body: Block[] };
  ar: { title: string; dek: string; body: Block[] };
};

export const ARTICLES: Article[] = [
  {
    slug: "why-your-pos-reports-lie",
    date: "2026-10-20",
    minutes: 6,
    tag: { en: "Data cleaning", ar: "تنظيف البيانات" },
    en: {
      title: "Why your cashier report can mislead you",
      dek: "Your cashier system adds up exactly what it was given. The trouble is what it was given.",
      body: [
        { t: "p", text: "You open the sales report, look at the top ten products, and decide what to reorder, what to discount and what to stop stocking. But the report can be misleading. Not because the cashier system is broken, but because the data going into it is written in different ways, and a report rarely notices." },
        { t: "h2", text: "One product, many names" },
        { t: "p", text: "When three cashiers enter the same can as بيبسي 330, ببسي and PEPSI 330ML, your report shows three products with modest sales instead of one bestseller. The real top seller drops out of your top ten, and you reorder it late." },
        { t: "ul", items: ["Alef variants: أ, إ, آ and ا written interchangeably", "Taa marbuta and haa: لبنة vs لبنه", "Yaa and alef maqsura: المراعي vs المراعى", "Arabic and English names for the same item"] },
        { t: "h2", text: "Fils that look like dinars" },
        { t: "p", text: "A price typed as 350 instead of 0.350 turns a can of soda into a 350-dinar item. One line like that can blow up a whole day's revenue or, if the system skips it, make a sale disappear. Because Jordanian prices have three decimals, this mistake is common and easy to miss." },
        { t: "h2", text: "Dates in three shapes" },
        { t: "p", text: "Arabic-Indic digits (١٥/٠٣/٢٠٢٦), Hijri dates (15/09/1447) and American-style 3/15/26 can all appear in the same column. Spreadsheets treat many of them as text, so they quietly fall out of any month-by-month comparison." },
        { t: "note", text: "A quick test: sort your product list alphabetically and scroll. If you see the same item twice within a few rows, your sales-by-product report is splitting it." },
        { t: "h2", text: "What to do about it" },
        { t: "p", text: "You don't need to retype anything. Start by measuring the problem: how many duplicates, how many invalid prices, how many dates that can't be read. That's what Idrak's free data check does, on the first 1,000 rows of your file. Then review the suggested fixes, and Idrak can apply the ones you approved to the next file too. It doesn't catch everything: a Hijri date written with the month's name, for example, still needs you." },
      ],
    },
    ar: {
      title: "ليش تقرير الكاشير ممكن يضلّلك",
      dek: "نظام الكاشير بيجمع بالزبط اللي انكتب فيه. المشكلة باللي انكتب فيه.",
      body: [
        { t: "p", text: "بتفتح تقرير المبيعات، بتشوف أعلى عشر أصناف، وبتقرّر شو تطلب وشو تعمل عليه عرض وشو توقّف. بس التقرير ممكن يضلّلك. مش لأنه النظام خربان، بل لأنه البيانات اللي داخلة عليه مكتوبة كل مرة بطريقة، والتقرير نادراً ما ينتبه." },
        { t: "h2", text: "صنف واحد، أسامي كثير" },
        { t: "p", text: "لما ثلاث كاشيرية يدخّلوا نفس العلبة كـ بيبسي 330 وببسي وPEPSI 330ML، التقرير بيطلعلك ثلاث أصناف مبيعها متوسط بدل صنف واحد هو الأكثر مبيعاً. الصنف الحقيقي بيطلع من قائمة العشرة الأوائل، وبتتأخر بطلبه." },
        { t: "ul", items: ["أشكال الألف: أ، إ، آ، ا بتنكتب مكان بعض", "التاء المربوطة والهاء: لبنة ولبنه", "الياء والألف المقصورة: المراعي والمراعى", "اسم عربي واسم إنجليزي لنفس الصنف"] },
        { t: "h2", text: "فلوس شكلها دنانير" },
        { t: "p", text: "سعر مكتوب 350 بدل 0.350 بيحوّل علبة المشروب الغازي لصنف حقّه 350 دينار. سطر واحد مثل هيك ممكن يخربط إيراد يوم كامل، أو يخفي بيعة إذا النظام تجاهله. ولأنه الأسعار بالأردن إلها ثلاث خانات عشرية، هالغلطة شائعة وسهل ما تنتبهلها." },
        { t: "h2", text: "تواريخ بثلاث أشكال" },
        { t: "p", text: "أرقام عربية (١٥/٠٣/٢٠٢٦)، وتواريخ هجرية (15/09/1447)، وصيغة أمريكية 3/15/26: كلها ممكن تكون بنفس العمود. الجداول بتتعامل مع كثير منها كنص، فبتطلع بهدوء من أي مقارنة شهرية." },
        { t: "note", text: "اختبار سريع: رتّب قائمة أصنافك أبجدياً وانزل فيها. إذا شفت نفس الصنف مرتين خلال كم سطر، فتقرير المبيعات حسب الصنف عم يقسمه." },
        { t: "h2", text: "شو الحل؟" },
        { t: "p", text: "مش لازم تعيد كتابة إشي. ابدأ بقياس المشكلة: قديش في تكرار، قديش في أسعار غلط، وقديش في تواريخ ما بتنقرأ. وهذا اللي بيعمله فحص البيانات المجاني من إدراك، على أول 1,000 صف من ملفك. بعدها راجع التصليحات المقترحة، وإدراك بيقدر يطبّق اللي وافقت عليه على الملف الجاي كمان. ما بيلقط كل إشي: التاريخ الهجري المكتوب باسم الشهر مثلاً لسا بدّه إياك." },
      ],
    },
  },
  {
    slug: "ramadan-stock-planning",
    date: "2026-11-03",
    minutes: 7,
    tag: { en: "Forecasting", ar: "التوقّعات" },
    en: {
      title: "Ramadan stock planning for mini-markets",
      dek: "Ramadan moves every year, and so does demand. Last year's sales are your best guide, if you line them up with the right calendar.",
      body: [
        { t: "p", text: "Ramadan 1448 is expected to begin around 8 February 2027, subject to the moon sighting. For a mini-market, the weeks before and during the month can bring the biggest swings of the year: some categories double, others go quiet, and the last ten nights and Eid behave differently again." },
        { t: "h2", text: "Compare Ramadan with Ramadan, not February with February" },
        { t: "p", text: "Because the Hijri calendar moves about eleven days earlier each year, comparing this February with last February mixes Ramadan days with ordinary ones. Line up last year's sales by Hijri date instead: the first days of Ramadan with the first days of Ramadan, the last ten nights with the last ten nights." },
        { t: "h2", text: "Categories that usually move" },
        { t: "ul", items: ["Dates, qamar el-din, Vimto and other drink concentrates", "Flour, sugar, oil, rice and lentils for home cooking", "Laban, labneh and dairy for suhoor", "Sweets, nuts and chocolate in the run-up to Eid"] },
        { t: "p", text: "Your own shop may differ: a mini-market near offices behaves differently from one in a residential street. That's exactly why your own history matters more than any general list." },
        { t: "h2", text: "Plan reorders around supplier lead times" },
        { t: "p", text: "Many suppliers get busy in the two weeks before Ramadan. Work backwards from the first day: if a supplier takes five days to deliver and you want stock on the shelf three days early, your order goes out eight days before. Do the same for the Eid peak." },
        { t: "note", text: "Watch the after-Eid hangover. Over-ordering for Eid can leave you with stock that sits on the shelf for months." },
        { t: "h2", text: "Where Idrak helps" },
        { t: "p", text: "Idrak's demand forecast takes Ramadan into account, but not Eid yet. It also suggests what to reorder from each supplier and prepares a message for you to review. The suggested quantity is based on your recent sales and isn't raised for Ramadan automatically, so adjust it yourself before you order." },
      ],
    },
    ar: {
      title: "تخطيط بضاعة رمضان للميني ماركت",
      dek: "رمضان بيتحرّك كل سنة، والطلب كمان. مبيعات السنة الماضية أحسن دليل إلك، إذا رتّبتها على التقويم الصح.",
      body: [
        { t: "p", text: "من المتوقّع إنه يبلّش رمضان 1448 حوالي 8 شباط 2027، حسب رؤية الهلال. بالنسبة للميني ماركت، الأسابيع اللي قبل الشهر وخلاله ممكن تجيب أكبر تقلّبات بالسنة: أصناف بتتضاعف، وأصناف بتهدى، والعشر الأواخر والعيد إلهم سلوك مختلف كمان." },
        { t: "h2", text: "قارن رمضان برمضان، مش شباط بشباط" },
        { t: "p", text: "لأنه التقويم الهجري بيتقدّم حوالي إحدعش يوم كل سنة، مقارنة شباط هالسنة بشباط الماضي بتخلط أيام رمضان بأيام عادية. رتّب مبيعات السنة الماضية حسب التاريخ الهجري: أول أيام رمضان مع أول أيام رمضان، والعشر الأواخر مع العشر الأواخر." },
        { t: "h2", text: "أصناف عادةً بتتحرّك" },
        { t: "ul", items: ["التمر وقمر الدين والفيمتو وباقي المشروبات المركّزة", "الطحين والسكر والزيت والرز والعدس للطبخ البيتي", "اللبن واللبنة والألبان للسحور", "الحلويات والمكسرات والشوكولاتة قبل العيد"] },
        { t: "p", text: "محلّك ممكن يكون مختلف: الميني ماركت اللي جنب المكاتب غير اللي بشارع سكني. وعشان هيك تاريخ مبيعات محلّك أهم من أي قائمة عامة." },
        { t: "h2", text: "خطّط الطلبيات حسب مدة توريد الموردين" },
        { t: "p", text: "كثير موردين بينشغلوا بالأسبوعين اللي قبل رمضان. احسبها بالعكس من أول يوم: إذا المورّد بياخد خمس أيام ليوصّل، وبدّك البضاعة على الرف قبل بثلاث أيام، يعني طلبيتك لازم تطلع قبل بثمان أيام. واعمل نفس الإشي لذروة العيد." },
        { t: "note", text: "انتبه لما بعد العيد. الطلب الزيادة للعيد ممكن يترك عندك بضاعة واقفة عالرف لشهور." },
        { t: "h2", text: "وين بيساعد إدراك" },
        { t: "p", text: "توقّع الطلب بإدراك بياخد رمضان بالحساب، بس لسا ما بياخد العيد. وبيقترح شو تطلب من كل مورّد، وبيجهّز رسالة تراجعها. الكمية المقترحة مبنية على مبيعاتك الأخيرة وما بتزيد لحالها عشان رمضان، فعدّلها بنفسك قبل ما تطلب." },
      ],
    },
  },
  {
    slug: "jofotara-e-invoicing-readiness",
    date: "2026-09-28",
    minutes: 8,
    tag: { en: "Compliance", ar: "الامتثال" },
    en: {
      title: "Preparing your shop for Jordan e-invoicing (JoFotara)",
      dek: "A plain-language checklist for getting your sales data ready for the national e-invoicing system.",
      body: [
        { t: "note", text: "This article is general guidance, not tax or legal advice. Requirements, deadlines and technical details change. Always check the official Income and Sales Tax Department (ISTD) sources or a licensed accountant before acting." },
        { t: "p", text: "Jordan's Income and Sales Tax Department has been rolling out a national electronic invoicing system, commonly known as JoFotara (جو فوترة). The aim is for invoices to be issued and reported in a standard electronic format. Which businesses must comply, and from when, depends on the rules ISTD publishes for each category of taxpayer." },
        { t: "h2", text: "Why your data matters before the software does" },
        { t: "p", text: "Whether you connect your cashier system directly or use the official portal, an electronic invoice can only be as good as the data behind it. Missing tax numbers, inconsistent product names, gaps in invoice sequences and wrong tax rates are much easier to fix in advance than after invoices start being rejected." },
        { t: "h2", text: "A readiness checklist" },
        { t: "ul", items: ["Your own registration details and tax number are correct and match your official records", "Business customers' tax numbers are recorded where required", "Every product has a clear name and the right sales tax treatment", "Invoice numbers are continuous, with no unexplained gaps or duplicates", "Returns and credit notes are linked to the original invoice", "Prices and totals use consistent decimals (JOD has three)"] },
        { t: "h2", text: "Talk to your cashier system provider early" },
        { t: "p", text: "Ask whether your current system supports e-invoicing integration, what it costs, and what you need to prepare. If your provider has a timeline, put it in your calendar alongside the official deadlines that apply to you." },
        { t: "h2", text: "Where Idrak helps" },
        { t: "p", text: "Idrak can help with one part of the preparation: matching product names written in different ways, and unifying dates and prices in your files. It isn't connected to JoFotara. It doesn't check tax numbers or invoice sequences, doesn't issue or submit invoices, and doesn't replace your accountant." },
      ],
    },
    ar: {
      title: "جهّز محلّك للفوترة الإلكترونية في الأردن (جو فوترة)",
      dek: "قائمة تحقّق بلغة بسيطة عشان تكون بيانات مبيعاتك جاهزة لنظام الفوترة الوطني الإلكتروني.",
      body: [
        { t: "note", text: "هذا المقال إرشاد عام، مش استشارة ضريبية أو قانونية. المتطلبات والمواعيد والتفاصيل الفنية بتتغيّر. ارجع دايماً للمصادر الرسمية لدائرة ضريبة الدخل والمبيعات أو لمحاسب قانوني قبل ما تتصرّف." },
        { t: "p", text: "دائرة ضريبة الدخل والمبيعات الأردنية عم تطبّق نظام فوترة وطني إلكتروني، معروف باسم «جو فوترة». الهدف إنه الفواتير تنصدر وتنبلّغ بصيغة إلكترونية موحّدة. ومين ملزم، ومن إمتى، بيعتمد على القواعد اللي بتنشرها الدائرة لكل فئة من المكلّفين." },
        { t: "h2", text: "ليش بياناتك أهم من البرنامج" },
        { t: "p", text: "سواء ربطت نظام الكاشير مباشرة أو استخدمت البوابة الرسمية، الفاتورة الإلكترونية جودتها من جودة البيانات اللي وراها. أرقام ضريبية ناقصة، أسماء أصناف مش متّسقة، فجوات بتسلسل الفواتير، ونسب ضريبة غلط: كلها أسهل بكثير تتصلّح بدري من بعد ما تبلّش الفواتير تنرفض." },
        { t: "h2", text: "قائمة الجاهزية" },
        { t: "ul", items: ["بيانات تسجيلك ورقمك الضريبي صحيحة ومطابقة لسجلاتك الرسمية", "الأرقام الضريبية لزبائنك من الشركات مسجّلة لما يكون مطلوب", "كل صنف إله اسم واضح ومعاملة ضريبة مبيعات صحيحة", "أرقام الفواتير متسلسلة، بدون فجوات أو تكرار غير مفسَّر", "المرتجعات والإشعارات الدائنة مربوطة بالفاتورة الأصلية", "الأسعار والمجاميع بخانات عشرية ثابتة (الدينار إله ثلاث خانات)"] },
        { t: "h2", text: "احكِ مع مزوّد نظام الكاشير بدري" },
        { t: "p", text: "اسأله إذا نظامك الحالي بيدعم الربط مع الفوترة الإلكترونية، وقديش الكلفة، وشو لازم تجهّز. وإذا عنده جدول زمني، حطّه بتقويمك جنب المواعيد الرسمية اللي بتنطبق عليك." },
        { t: "h2", text: "وين بيساعد إدراك" },
        { t: "p", text: "إدراك بيساعدك بجزء واحد من التجهيز: توحيد أسماء الأصناف المكتوبة بأكثر من طريقة، وتوحيد التواريخ والأسعار بملفاتك. بس مش مربوط بجو فوترة. ما بيفحص الأرقام الضريبية ولا تسلسل الفواتير، وما بيصدر فواتير ولا بيبعثها، وما بيغني عن محاسبك." },
      ],
    },
  },
];

export const getArticle = (slug: string) => ARTICLES.find((a) => a.slug === slug);
