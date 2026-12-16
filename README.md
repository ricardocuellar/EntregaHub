# EntregaHub — desarrollo local

Aplicación de entregables privados con colaboradores, versiones, comentarios y aprobación. Backend Django REST Framework; frontend React/TypeScript. Administrador, colaborador y cliente.

## Qué contiene este paquete

- SPEC.md: comportamiento y criterios esenciales.
- PERMISOS.md: quién puede hacer qué y en qué proyectos.
- ESTADOS.md: revisión, decisiones, conservación y reintentos.
- TAREAS.md: implementación, evidencia disponible y pendientes por bloque.
- AGENTS.md: procedimiento de trabajo con IA.
- RECORRIDO.md: escenario ficticio para explicar el producto.


## Estado

Existe una aplicación local con Django REST Framework en `backend/`, React/TypeScript/Vite en `frontend/` y PostgreSQL mediante Docker Compose. Están implementados:

- Sesión con cookie HttpOnly y CSRF en login, logout y escrituras; tres roles y acceso por asignación a proyecto y organización del cliente.
- Gestión de cuentas, clientes, proyectos y participantes desde React, con autorización en el servidor.
- Entregables, carga de PDF validado de hasta 10 MiB, versiones numeradas y descarga privada como adjunto. Los borradores no son visibles al cliente.
- Comentarios por versión, comentarios internos de borrador, envío a revisión, solicitud de cambios y aprobación por cliente. Decisiones con clave de solicitud, reintentos y protección transaccional ante concurrencia.
- Historial paginado y resumen de proyectos, entregables, estados y actividad autorizada.

Aprobar V2 cierra nuevos comentarios en V1 y V2 para todos los roles sin cambiar estados anteriores, conversaciones, decisiones ni PDF. Una aprobación de otro entregable no afecta ese cierre; crear o enviar una versión sin aprobar tampoco lo dispara. V3 mantiene sus propios permisos. La API expone `comments_locked` calculado y de solo lectura; React oculta el formulario y explica el cierre, y el servidor rechaza con 409 los comentarios sobre versiones visibles cerradas, incluso desde una pantalla desactualizada.

Es un entorno de desarrollo HTTP local: Compose usa `runserver` y Vite. No hay publicación acreditada ni proxy HTTPS o servidor WSGI de producción configurados en Compose. La existencia de funciones o pruebas no acredita todos los criterios de aceptación; véase TAREAS.md.

## Abrir la aplicación

Requisitos: Docker con Compose; Python 3 en el equipo si se necesita generar el entorno. Ejecutar desde la raíz del repositorio. Si el entorno ya está preparado:

```sh
docker compose up -d
docker compose ps
```

Abrir <http://localhost:5174/> (puerto predeterminado); la aplicación lleva al acceso o al resumen. Vite redirige `/api` al backend dentro de Compose. El backend no publica un puerto propio al equipo.

Para una instalación local nueva, los pasos disponibles son:

```sh
python3 generar_env.py
docker compose up -d --build
docker compose exec -T backend python manage.py migrate
docker compose exec -T backend python manage.py seed_projects_demo
```

`generar_env.py` crea `.env` solo si no existe y conserva uno existente. No versionar ni compartir sus secretos. `seed_projects_demo` prepara cuentas y asignaciones ficticias en desarrollo; las cuentas nuevas usan la contraseña privada configurada en `DEMO_PASSWORD` y las existentes conservan su contraseña. Las cuentas principales son `admin.demo`, `colaborador.demo` y `cliente.demo`. Esta secuencia se documenta desde el código; no se repitió una instalación desde cero en la revisión documental.

Opcionalmente, `docker compose exec -T backend python manage.py seed_delivery_demo` añade dos ejemplos de PDF al proyecto demo existente. Son estados preparados, sin decisiones humanas; no demuestran el recorrido de aprobación. Estos comandos de preparación escriben en la base local y no forman parte de las pruebas aisladas.

## Ejecutar las comprobaciones

Con los contenedores levantados, la comprobación de configuración es:

```sh
docker compose exec -T backend python manage.py check
```

Los siguientes grupos de backend tienen resultados disponibles. Django usa una base de pruebas separada; sus fixtures generan PDF en directorios temporales. No requieren ejecutar los comandos de datos demo.

```sh
# Integridad de aprobación y cierre: 7 casos.
docker compose exec -T backend python manage.py test deliveries.test_approval_integrity --noinput --verbosity 2

# Acceso, comentarios, transacciones y contrato: 23 casos.
docker compose exec -T backend python manage.py test deliveries.test_comment_access deliveries.test_comments.CommentTransactionTests deliveries.test_versions.VersionApiTests.test_real_session_csrf_and_server_metadata deliveries.test_versions.VersionApiTests.test_server_fields_rejected_without_changes --noinput --verbosity 1

# Historial, decisiones, concurrencia y recorrido: 24 casos.
docker compose exec -T backend python manage.py test deliveries.test_history.HistoryTests deliveries.test_decisions.DecisionTests deliveries.test_decision_concurrency.DecisionTransactionTests deliveries.test_comment_journey --noinput --verbosity 1
```

Pruebas del frontend con los módulos TSX/HTTP reales y hooks/fetch controlados; no equivalen a una ejecución en navegador:

```sh
docker compose exec -T frontend node --experimental-vm-modules --test tests/comment-access.node.mjs tests/decisions.node.mjs
```

`frontend/tsconfig.json` incluye solo `src`. Para comprobar también los archivos TSX de `tests`, se utilizó una configuración temporal dentro del contenedor, sin cambiar la del proyecto:

```sh
docker compose exec -T frontend node --input-type=module <<'JS'
import fs from 'node:fs';
import { spawnSync } from 'node:child_process';
const dir = fs.mkdtempSync('/tmp/entregahub-typecheck-');
try {
  const config = dir + '/tsconfig.json';
  fs.writeFileSync(config, JSON.stringify({
    extends: '/app/tsconfig.json', include: ['/app/src', '/app/tests'],
  }));
  const result = spawnSync('./node_modules/.bin/tsc', ['--project', config], { stdio: 'inherit' });
  process.exitCode = result.status ?? 1;
} finally {
  fs.rmSync(dir, { recursive: true });
}
JS
```

El build se ejecuta con `docker compose exec -T frontend npm run build`; incluye los tipos de `src` y genera `frontend/dist`. Esa carpeta está versionada: revisar su diff antes de guardar cambios. El build no sustituye la comprobación de tipos de `tests`.

## Evidencia disponible y pendientes

Resultados de las ejecuciones anteriores de implementación y verificación, correspondientes al código conservado en `72488d8` y `82c3129`; no son pruebas nuevas de esta actualización documental:

| Comprobación | Evidencia disponible |
|---|---|
| Regresión antes del arreglo | El recorrido y la carrera aprobación V2/comentario V1 fallaron con 201 donde se esperaba 409. |
| Integridad de aprobación | 7/7 pasan; las dos carreras entre versiones también pasaron al reejecutarse después del último ajuste de aserciones. |
| Acceso, comentarios, transacciones y contrato | 23/23 pasan. |
| Historial, decisiones, concurrencia y recorrido | 23 pasan inicialmente; una expectativa de contrato falló por faltar `comments_locked`, se corrigió y ese caso pasó al reejecutarse. |
| Frontend con hooks/fetch controlados | 34/34 pasan, incluidos cierre, conversación, estados, roles y respuesta 409. |
| Tipos de `src` y `tests` | Pasan tras corregir tres errores de tipos en dos escenarios de timeout, conservando sus aserciones. |
| Configuración y build | `manage.py check` sin incidencias; TypeScript de `src` y build de Vite correctos. No acredita configuración de producción. |

La cobertura disponible comprueba conservación de datos y bytes/hash de PDF, comentarios internos, aislamiento entre entregables, V3 y ambos órdenes de confirmación entre aprobación y comentario. No se ha ejecutado una batería global sobre este último cambio ni se declara una validación completa de CA01–CA10.

Queda observar manualmente en un entorno aislado: V1/V2 con historial y descarga conservados, formulario oculto y explicación del cierre; una pantalla antigua que recibe 409 al intentar comentar; V3 y el otro entregable con sus permisos; y el recorrido completo de los tres roles en escritorio y móvil. Con Vite se pueden abrir `/tests/comment-access.html` y `/tests/decisions.html`: usan React DOM y respuestas HTTP ficticias, sin acceder al backend. Su ejecución visual no está acreditada por las pruebas de Node ni por la revisión de tipos.

También quedan pendientes HTTPS y despliegue, servidor de producción, comprobar persistencia tras reinicios, respaldo/restauración en un entorno separado y procedimiento de actualización/reversión. No se declara publicada la aplicación.

## Fuentes y versiones

El alcance viene de SPEC.md, PERMISOS.md y ESTADOS.md, con tres roles, versiones y aprobación. No usar recursos antiguos de dos roles/sin versiones. Las dependencias están fijadas en `backend/requirements.txt` y `frontend/package.json`/`package-lock.json`; Compose usa PostgreSQL 17.12. La evidencia anterior corresponde a desarrollo local y no acredita publicación.
