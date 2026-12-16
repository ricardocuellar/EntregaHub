# EntregaHub — estado de los bloques

T01–T06 tienen implementación en el código actual; T07 está parcialmente implementado y T08 sigue pendiente como bloque operativo. Esto no significa que todos sus criterios de aceptación estén verificados.
La evidencia disponible procede de las ejecuciones de implementación y verificación del cierre de comentarios, conservadas con el código de `72488d8` y las correcciones de pruebas de `82c3129`. No se repitieron pruebas al actualizar estos documentos. README.md contiene los comandos y el detalle de resultados.

| ID | Bloque | Implementación | Evidencia disponible y pendiente |
|---|---|---|---|
| T01 | Starter Django/DRF + React/TypeScript | Backend, frontend, PostgreSQL y Compose presentes. | Contenedores observados en marcha; `manage.py check` y build correctos. Falta reproducir instalación desde cero con estas instrucciones. |
| T02 | Sesiones, CSRF, cuentas y PostgreSQL | Login/logout, sesión HttpOnly, CSRF y cuentas por rol. | Las pruebas del recorrido usan sesión y CSRF reales; hay pruebas de autoría y desactivación. No se acredita CA01 completo ni recorrido visual de acceso/logout. |
| T03 | Clientes/proyectos y asignaciones | Gestión en React/DRF, tres roles, pertenencia a organización y asignaciones por proyecto. | Accesos permitidos/indebidos y revocación cubiertos en las pruebas de comentarios y decisiones. La existencia de otras pruebas no acredita su ejecución ni CA02 completo. |
| T04 | Entregables, PDF privado y versiones | Creación, validación de PDF, numeración, descarga privada y conservación. | Contrato, rechazo de campos del servidor, descarga y conservación de bytes/hash comprobados en los grupos ejecutados. Falta evidencia completa de CA03–CA05, incluido el conjunto de validaciones PDF y cargas concurrentes. |
| T05 | Comentarios y revisión | Comentarios por versión, borradores internos y envío a revisión. | Acceso, límites de texto, visibilidad interna, recorrido y transacciones comprobados en los grupos ejecutados. Falta validación visual completa de los tres roles. |
| T06 | Aprobación e historial | Aprobar/solicitar cambios, historial, decisiones idempotentes y cierre de comentarios en la aprobada y todas las anteriores del mismo entregable. | 7 pruebas de integridad pasan; hay resultados satisfactorios de decisiones y concurrencia. Regresión previa reprodujo 201 en lugar de 409; después pasan cierre para tres roles, aislamiento, V3 y ambos órdenes de carrera. No se acredita una batería global. |
| T07 | Pruebas integradas e interfaz terminada | Resumen, historial paginado y manejo de carga, errores, reintentos y abortos. | 34 pruebas Node del frontend y tipos de `src`/`tests` pasan; contrato de historial corregido y reejecutado. Pendientes React DOM en navegador, recorrido completo, escritorio/móvil y batería global. |
| T08 | Publicación y operación | Compose de desarrollo; base en volumen y archivos privados bajo `backend/`. | Pendientes HTTPS, servidor de producción, publicación, persistencia comprobada tras reinicios, respaldo/restauración y actualización/reversión; CA09–CA10 no cerrados. |

Orden de continuación: completar la observación en navegador y móvil y la verificación global de T07; después abordar T08. No marcar publicación, restauración ni criterios completos como verificados por existir código o comandos.

