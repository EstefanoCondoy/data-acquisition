# Registro de revisión y uso de IA

- Solicitud: revisar el notebook, implementar M1/M3/M5/M7 con pruebas, no alterar módulos B.
- IA: se aceptaron funciones separadas, pruebas con fixtures sintéticos y métricas reproducibles.
- Se rechazó declarar resultados reales sin HTML/gold; no se puede fingir revisión humana.
- Pendiente: acuerdo de interfaces con B, inspección DOM y robots, anotación manual de 25
  fichas y revisión de las 25 de B, qrels de ambos, revisión independiente de M2/M4/M6/M8.
- Las pruebas propias no sustituyen las pruebas independientes del compañero ni su aprobación.

## M3 — Extracción clásica (1 de enero de 2027)

- Desarrollo: EstefanoCondoy (A). Revisión independiente: Cesarbmm (B).
- Issue: [#3](https://github.com/EstefanoCondoy/data-acquisition/issues/3).
- Rama: `feature/classical-scraper`, desde `main` (`8a7fa16`).
- Se revisaron la consigna, el código previo, el diccionario de datos, los
  commits y el estado remoto. Se afinó el extractor clásico, sus validaciones
  y diagnósticos; no se cambió el M1 ni se implementó el M2.
- Pruebas del desarrollador: `python -m pytest -q`, 21 aprobadas (12 M3, 9 M1),
  con HTML sintético y registro de adquisición simulado; evidencia en
  `docs/evidence/m3/verification.txt`. No equivale a la revisión independiente.
- Uso de IA: se utilizó ChatGPT para analizar el repositorio y la consigna,
  identificar deficiencias del borrador, proponer e implementar mejoras del
  extractor determinista, ampliar los casos de prueba, ejecutar pruebas locales
  y redactar la documentación de resultados. El desarrollador deberá verificar
  y comprender los cambios. No se usó un LLM para extraer atributos de libros,
  generar anotaciones humanas ni sustituir la revisión de César.
- PR y commit integrado: pendientes. Revisión independiente, pruebas del
  compañero y ejecución con fichas reales de M2: pendientes.
