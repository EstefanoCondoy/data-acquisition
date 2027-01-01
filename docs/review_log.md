# Registro de revisión y uso de IA

## M5 — Evaluación de calidad y robustez (1 de enero de 2027)

- Desarrollador: EstefanoCondoy (A). Revisor: Cesarbmm (B).
- Issue: [#5](https://github.com/EstefanoCondoy/data-acquisition/issues/5).
- Rama: `feature/validation`, creada desde `main` (`8a7fa16`).
- Se revisaron el contrato y la consigna; se implementaron comparaciones por
  campo/global, diagnósticos, latencia, costo y evaluación de variantes locales.
- Pruebas del desarrollador: fixtures sintéticos, cálculos manuales y tres CLI
  sin acceso a red. 20 aprobadas en esta rama (11 M5 y 9 M1) y 32 en la copia
  temporal conjunta M1 + M3 + M5. Evidencia en `docs/evidence/m5/verification.txt`.
- Uso de IA: ChatGPT apoyó la revisión de los requisitos y contratos, el diseño
  e implementación del evaluador, la detección de casos límite, el desarrollo y
  ejecución de pruebas offline y la documentación. No produjo anotaciones gold,
  juicios humanos, resultados del LLM ni sustituyó la revisión independiente.
- Pendientes: datos reales de M2/M4, anotaciones cruzadas, evaluación real,
  análisis de errores, revisión de César, enlace a PR y commit integrado.

## Registro inicial

- Solicitud: revisar el notebook, implementar M1/M3/M5/M7 con pruebas, no alterar módulos B.
- IA: se aceptaron funciones separadas, pruebas con fixtures sintéticos y métricas reproducibles.
- Se rechazó declarar resultados reales sin HTML/gold; no se puede fingir revisión humana.
- Pendiente: acuerdo de interfaces con B, inspección DOM y robots, anotación manual de 25
  fichas y revisión de las 25 de B, qrels de ambos, revisión independiente de M2/M4/M6/M8.
- Las pruebas propias no sustituyen las pruebas independientes del compañero ni su aprobación.
