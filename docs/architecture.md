# Contratos propuestos (pendientes de acuerdo con B)

M1 descubre enlaces y guarda data/raw/catalogue, data/processed/urls.csv. M2 consume
ese manifiesto y guarda fichas originales y crawl_log.csv. M3 y M4 consumen la misma
copia local; M5 compara ambos contra las anotaciones humanas. M6 prepara corpus
y M7 produce rankings consumidos por M8.

No se descargan imágenes. Pausa de al menos 1 s por host; no se esquivan límites.
Inspección preliminar: catálogo principal y page-2 muestran 20 resultados de 1.000
y diferencian las fichas individuales. La lectura de robots.txt no estuvo disponible.
No hubo autorización para inspección directa del DOM; los selectores implementados
son hipótesis a comprobar con cinco fichas reales y DevTools por ambos estudiantes.
La prueba local usa HTML sintético, no una captura del sitio.

Riesgos: cambio de clases article.product_pod, li.next, product_main, star-rating;
tabla de información reordenada; ausencia de descripción; cambios en enlaces relativos.
No se afirma cobertura de 1.000 ni verificación de robots hasta la captura real.
