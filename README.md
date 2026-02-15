# نظارت بین‌المللی بر گذار دموکراتیک ایران
## ابعاد، انتخاب‌ها و انتظارات

**نویسنده:** مهدی سالم  
**تاریخ آغاز:** ژوئن ۲۰۲۵  
**موتور حروف‌چینی:** XeLaTeX + XePersian

### ساختار پروژه
'''text
iran-transition-monitoring/  
├── main.tex # فایل اصلی  
├── references.bib # منابع  
├── glossary.tex # واژه‌نامه  
├── preamble/ # تنظیمات  
├── chapters/ # فصول  
├── appendices/ # پیوست‌ها  
├── figures/ # تصاویر و نمودارها  
├── tables/ # جداول بزرگ  
├── fonts/ # فونت‌ها  
└── output/ # خروجی PDF
'''

### کامپایل
```bash
xelatex main.tex
biber main
makeglossaries main
xelatex main.tex
xelatex main.tex
```
