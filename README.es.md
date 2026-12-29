![Ray Cluster Manager de Synaphi: todos tus PC en una ventana pequeña y Escritorio remoto con un clic](docs/images/banner.png)

# RCM (Ray Cluster Manager)

[English](README.md) · [한국어](README.ko.md) · [日本語](README.ja.md) · **Español** · [简体中文](README.zh-CN.md)

**Todos tus PC con Windows en una ventana pequeña: temperatura, carga, ocupación del disco y Escritorio remoto con un clic.**

[Descargar](https://github.com/Synaphi/rcm/releases/latest) · [Instalar](#instalar) · [Deja que tu IA lo configure](#deja-que-tu-ia-lo-configure) · [Cómo leer la ventana](#cómo-leer-la-ventana) · [¿Es seguro?](#es-seguro)

*Todos los nombres, direcciones y valores de las imágenes son inventados.*

Si tienes un PC de sobremesa, un portátil y otro equipo en el salón, seguramente te levantas o te conectas a cada uno solo para ver si un trabajo sigue en marcha o si un disco está lleno. RCM lo muestra de un vistazo.

- **Sin servidor y sin registro.** La lista de PC viene de [Tailscale](https://tailscale.com) y los equipos se responden directamente entre sí.
- **Lecturas reales.** Carga, temperatura y potencia de CPU y GPU, memoria, espacio en disco, temperatura del SSD y velocidad de red.
- **Escritorio remoto con un clic.** Selecciona un PC y pulsa **RDP**. La contraseña la pide el propio Windows.
- **Te avisa.** Muestra una notificación cuando una CPU se calienta demasiado, la unidad C: se llena o el RCM de un PC deja de responder.
- **También sirve con un solo PC.** Sin Tailscale muestra únicamente este equipo.
- **Pensado para asistentes de IA.** Incluye una guía escrita para ellos, así que la IA de tu PC puede encargarse de la configuración.

El nombre es una herencia. Las primeras versiones gestionaban un clúster de cálculo Ray. Esta no ejecuta Ray.

## Cómo leer la ventana

![La ventana principal con números del 1 al 12](docs/images/main-guide.png)

| N.º | Qué muestra |
|---|---|
| 1 | **Fleet**: PC en línea, carga media de CPU, la CPU más caliente, y memoria y tráfico de red de todos los PC juntos |
| 2 | **Estado**: la primera línea es el estado o problema actual. La segunda son curiosidades que van pasando |
| 3 | **Node**: el PC. `●` en línea, `○` sin conexión, `◐` valores antiguos. `(me)` es este PC |
| 4 | **C/G%**: carga de CPU / carga de GPU. En un PC sin conexión, cuánto hace que se vio por última vez |
| 5 | **Tmp**: temperatura de la CPU / de la GPU NVIDIA, en °C |
| 6 | **RAM**: en uso / instalada, en GB |
| 7 | **Disk C:/SSD**: ocupación de C: y temperatura del SSD |
| 8 | **CPU/GPU W**: potencia de la CPU y de la GPU NVIDIA, en vatios |
| 9 | **Png**: tiempo de respuesta en milisegundos |
| 10 | **Cn**: cable (`Eth`) o wifi (`Wi`), y el nombre de la red |
| 11 | **RDP**: abre una conexión de Escritorio remoto con el PC seleccionado |
| 12 | **Cleanup**: busca procesos olvidados en este PC |

Una fila naranja ha superado un límite de aviso, una roja un límite crítico y una gris está sin conexión. `--` significa que el PC no ofrece esa lectura.

## Qué más hace

### Setup: ¿qué le falta a cada PC?

![Pestaña Setup: tabla de PC y programas con OK, missing y offline](docs/images/setup.png)

Anota los programas que quieres tener en todas partes y verás dónde falta alguno. Haz clic en una celda `missing` para instalarlo. RCM trae tres comprobaciones: si se inicia al iniciar sesión, si está instalado el controlador del sensor de temperatura y si hay un reinicio pendiente. Puedes añadir las tuyas en un pequeño archivo de texto, como Git y 7-Zip en esta imagen. El apartado 7 de [AI_GUIDE.md](AI_GUIDE.md) (en inglés) explica cómo.

Un PC solo acepta instalaciones pedidas desde otro PC después de que autorices a ese otro PC. Consulta [¿Es seguro?](#es-seguro)

### Process Cleanup: ¿qué han dejado abierto mis herramientas?

![Process Cleanup: un proceso recomendado, uno por revisar y uno protegido, con detalles](docs/images/cleanup.png)

Los editores, los servidores de desarrollo y las herramientas de IA suelen dejar procesos abiertos. RCM los muestra con el motivo y los marca como *Recommended* (se recomienda cerrarlo), *Review* (revísalo tú) o *Protected* (no se puede cerrar). No se cierra nada hasta que pulsas **End Selected**.

### Ajustes y ayuda

| PC y cuentas de Escritorio remoto | Límites de aviso |
|---|---|
| ![Ajustes: nombres, direcciones y cuentas de Escritorio remoto](docs/images/settings-nodes.png) | ![Ajustes: límites de temperatura, CPU y memoria](docs/images/settings-monitoring.png) |

La ventana está en inglés. La ayuda incluida se puede leer en español, inglés, coreano, japonés y chino.

![Ayuda en español dentro de RCM](docs/images/help-es.png)

## Instalar

Necesitas Windows 10 (1809) o posterior de 64 bits, instalado en la unidad C:, y una cuenta de administrador.

1. **Para más de un PC**, instala Tailscale en cada uno e inicia sesión con la misma cuenta. Para uno solo, omite este paso.
2. Descarga `RCM-Setup-<versión>.zip` desde [Releases](https://github.com/Synaphi/rcm/releases/latest) y **extráelo todo**.
3. Haz doble clic en `Install.cmd` y acepta la solicitud de administrador.
4. Repite los pasos 2 y 3 en cada PC con Windows. Los demás aparecen en unos 30 segundos.

El instalador ofrece añadir [PawnIO](https://pawnio.eu), un controlador de otro autor. Hace falta para la temperatura de la CPU. Todo lo demás funciona sin él. Los textos del instalador están en inglés.

**Para conectarte con Escritorio remoto**, el otro PC necesita Windows Pro o superior, con Escritorio remoto activado en Configuración de Windows > Sistema. Puedes guardar el nombre de su cuenta en RCM, en Settings > Nodes & RDP.

**Para actualizar**, ejecuta el `Install.cmd` del ZIP más reciente. Tus ajustes se conservan. **Para quitarlo**, ejecuta `Uninstall.cmd`. Pregunta antes de borrar tus ajustes.

### Windows mostrará un aviso

El programa **no tiene firma de código**, así que SmartScreen puede mostrar «Windows protegió su PC» y un antivirus puede quejarse de un programa que no conoce. No desactives tu protección por él. Puedes:

- comparar el SHA-256 del ZIP con el de la página de la versión: `Get-FileHash .\RCM-Setup-<versión>.zip`
- o [compilar el programa tú mismo](#compilarlo-tú-mismo) a partir de este código

Los PC con Control inteligente de aplicaciones activado no pueden ejecutar RCM.

## Deja que tu IA lo configure

**Es la forma recomendada.** Cada PC es distinto, y RCM se hizo pensando en los asistentes de IA. Incluye [AI_GUIDE.md](AI_GUIDE.md) (en inglés), con todos los ajustes, las comprobaciones de solo lectura, la API HTTP y las reglas que debe seguir una IA. No hace falta que aprendas los ajustes por tu cuenta.

1. Instala RCM como se explica arriba.
2. Abre un asistente de IA que pueda trabajar en tu PC, como Claude Code o Codex. Un chat en una página web no sirve, porque no puede ver tu PC.
3. Pega este texto:

```text
Lee "C:\Program Files\RayClusterManager\AI_GUIDE.md" y configura RCM para este PC.
Primero mira sin cambiar nada. Después dime qué propones y pregúntame antes de cada cambio.
```

Por ejemplo, puede averiguar por qué falta una temperatura, ajustar los límites de aviso a tu equipo, poner nombres claros a tus PC, preparar las cuentas de Escritorio remoto y añadir tus propios programas a la pestaña Setup.

La guía indica a la IA que pida tu permiso antes de instalar, reiniciar o quitar nada, y que nunca pida una contraseña. Aun así, lee lo que propone antes de aceptar.

## ¿Es seguro?

RCM se ejecuta como administrador, porque Windows solo da acceso a los sensores de la CPU a los administradores. Por eso conviene saber qué hace:

- Solo responde a este PC y a las direcciones del rango que usa Tailscale. Las demás conexiones, como las de tu wifi o de internet, se cortan antes de leer nada, aunque el firewall esté desactivado. SECURITY.md describe una excepción poco frecuente.
- Los demás dispositivos de tu tailnet pueden **leer** los valores, los nombres de los PC y los avisos. Cualquier cambio (instalar un elemento, ejecutar un script registrado) se rechaza salvo que añadas la dirección de quien lo pide a `controller_ips`. La lista está vacía al principio, y se rechazan incluso las peticiones de otros programas del mismo PC.
- Nunca pide, guarda ni envía una contraseña. No tiene registro de usuario, telemetría ni actualización automática.
- No abras nunca el puerto 8866 a internet.

Los detalles y los límites están en [SECURITY.md](SECURITY.md) (en inglés).

## Si algo no cuadra

| Ves esto | Haz esto |
|---|---|
| La temperatura de la CPU es `--` | Instala PawnIO haciendo clic en su celda de la pestaña Setup y reinicia RCM |
| La temperatura y la potencia de la GPU son `--` | RCM solo las lee en tarjetas NVIDIA. Con gráficos AMD e Intel muestra la carga |
| Un PC está en línea pero sin valores | Inicia RCM en ese PC. Si lo instalaste antes que Tailscale, ejecuta `Install.cmd` otra vez |
| Solo aparece este PC | Comprueba que Tailscale usa la misma cuenta en todos los PC |
| La ventana ha desaparecido | Al cerrarla, RCM sigue en marcha. Haz doble clic en su icono del área de notificación para abrirla, o clic derecho para salir |

Los ajustes y el registro están en `%APPDATA%\RayClusterManager`. Aún sin probar: Windows 10, equipos con tarjetas gráficas AMD o Intel y equipos con directivas de empresa.

## Compilarlo tú mismo

Necesitas Python 3.12 de 64 bits. El script prueba el código, crea el EXE, lo ejecuta en un perfil temporal y genera `release\RCM-Setup-<versión>.zip`. No instala RCM. Los paquetes que necesita se guardan en `.venv` y `build`, dentro de esta carpeta.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

Las imágenes de arriba salen de `docs\make_screenshots.py`, que abre el programa real con una lista de PC inventada.

## Soporte

Es una herramienta personal que se comparte tal cual. Los informes de errores son bienvenidos en Issues, pero no se puede prometer ayuda individual ni respuestas rápidas. Antes de publicar un registro o una imagen, quita los nombres de los PC, los nombres de cuenta y las direcciones.

## Licencia

[Apache License 2.0](LICENSE). Copyright 2026 Synaphi. Las partes de otros autores figuran en [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Tailscale, PawnIO, Windows y Ray pertenecen a sus propietarios, y RCM no tiene relación con ellos.
