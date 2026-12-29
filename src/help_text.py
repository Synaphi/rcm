"""The Help page in five languages. render() fills in this PC's own values."""

from __future__ import annotations

DOCUMENTS = {
    "English": """\
RCM HELP
========

This PC
{host} on {local_ip}  |  RCM agent port: {rcm_port}  |  Device list: Tailscale

1. Quick start
- RCM shows every PC on your tailnet, its health, and opens RDP. It does not run Ray or any compute jobs.
- Run RCM as administrator on each Windows PC so CPU temperatures and power, the firewall check, and Process Cleanup work.
- Each Windows PC runs a small RCM agent on port {rcm_port}. Other PCs read its metrics from there.

2. Main window
- Fleet: PCs online out of all listed devices, average CPU, the hottest CPU, total RAM, and network traffic.
- Agents: how many Windows PCs answered with metrics. A silent agent means RCM is not running there or its firewall rule is missing.
- Node rows: ● online, ○ offline, ◐ values are old. An offline row shows how long ago Tailscale last saw the device.
- Usage: C/G% is the CPU and, after the slash, the GPU in %, e.g. 37/85. Built-in graphics count too.
- Temperature: Tmp is the CPU and, after the slash, the NVIDIA graphics card in °C, e.g. 52/71°. A PC without such a card shows the CPU only.
- Power: CPU/GPU W shows independent CPU package and NVIDIA GPU package readings in watts, e.g. 126 / 186. The slash separates two readings; it is not a ratio or a total. Missing or stale readings show --.
- RDP: select a Windows PC and press RDP. Linux devices are listed, but they have no RCM agent or RDP.
- Cleanup, Fit Screen, Logs, and Settings are on the bottom row.

3. The node list comes from Tailscale
- Add a PC by signing it in to the same tailnet. Remove one by deleting it in the Tailscale admin console. Every RCM follows within about {poll} seconds; nothing is pushed between PCs.
- Windows and Linux devices are listed by default. Settings > Network > Device types narrows or widens the list.
- Settings > Nodes & RDP only renames a device, sets its RDP account and port, or hides it on this PC.
- If Tailscale is not running, RCM keeps showing the last known list and says so.

4. RDP and credentials
- Configure an explicit local account such as HOST\\user. Windows Hello PIN is not an RDP password.
- A saved TERMSRV credential is reused only when its username matches the configured RDP account.

5. Settings
- General: this PC's Tailscale IP (auto), launch at sign-in, and display scaling.
- Network: refresh intervals, device types, and the firewall check.
- Monitoring: temperature and usage thresholds.
- Nodes & RDP: display names, RDP accounts and ports, and hiding devices.
- Cleanup: Process Cleanup timing.

6. Add a PC
- Install Tailscale and sign in to the same tailnet. When reinstalling Windows, keep the same Tailscale device so its IP stays the same.
- Run Install.cmd from the RCM package on that PC, after Tailscale is installed there.
- Press Settings > Network > Check firewall so port {rcm_port} is open on the Tailscale adapter.
- To RDP into that PC, enable Remote Desktop there and set its RDP account in Settings > Nodes & RDP.

7. Monitoring and troubleshooting
- Old values (◐) mean the agent on that PC stopped refreshing. Restart RCM on that PC.
- A Windows PC that is online in Tailscale but shows no metrics is not running RCM, or its firewall rule is missing.
- Logs > Trouble keeps each warning with a snapshot of the fleet. Copy Diag copies the current state.

8. Safety
- Keep port {rcm_port} limited to the trusted tailnet.
- Installs and remote tasks are accepted only from this PC and from the IPs in its controller_ips setting. That list is empty by default.

9. Process Cleanup
- Cleanup scans this PC only. Keep the Recommended timing defaults unless diagnosing a special case.
- Review candidates manually. RCM revalidates the exact process identity before ending it; ignored identities stay excluded.

10. Setup tab and helpers for AI agents
- Setup (the tab next to Nodes) shows which PC has each item of its apps.json installed: ✔ OK, ☐ missing, ⚠ check, - n/a. Click a cell for details.
- Install: click a ☐ missing cell to install that item on that PC at once. Click a PC name or an item name (or Install all missing) to install everywhere it is missing after one confirmation. Right-click a cell for Remove, Re-check and Show log. Another PC installs only if this PC is in its controller_ips.
- Each RCM checks its own PC at start, when the tab opens, and every 10 minutes.
- /apps and /apps/fleet return the Setup table as JSON. All of these are read-only.
""",
    "한국어": """\
RCM 도움말
==========

이 PC
{host} · {local_ip}  |  RCM 에이전트 포트: {rcm_port}  |  기기 목록: Tailscale

1. 빠른 시작
- RCM은 tailnet의 모든 PC와 상태를 보여주고 RDP를 엽니다. Ray나 연산 작업은 실행하지 않습니다.
- CPU 온도·전력, 방화벽 확인, 프로세스 정리가 작동하도록 각 Windows PC에서 RCM을 관리자 권한으로 실행합니다.
- 각 Windows PC는 포트 {rcm_port}에서 작은 RCM 에이전트를 실행합니다. 다른 PC는 여기서 지표를 읽습니다.

2. 메인 화면
- Fleet: 목록의 기기 중 온라인 PC 수, 평균 CPU, 가장 뜨거운 CPU, 전체 RAM, 네트워크 사용량입니다.
- Agents: 지표를 보내온 Windows PC 수입니다. 응답이 없으면 그 PC에서 RCM이 꺼져 있거나 방화벽 규칙이 없습니다.
- 노드 행: ● 온라인, ○ 오프라인, ◐ 오래된 값. 오프라인 행은 Tailscale이 마지막으로 본 뒤 지난 시간을 보여줍니다.
- 사용량: C/G%는 CPU 사용량이며, / 뒤는 GPU 사용량(%)입니다(예: 37/85). 내장 그래픽도 표시합니다.
- 온도: Tmp는 CPU 온도이며, / 뒤는 NVIDIA 그래픽카드 온도(°C)입니다(예: 52/71°). 그래픽카드가 없는 PC는 CPU만 표시합니다.
- 전력: CPU/GPU W는 CPU 패키지와 NVIDIA GPU 패키지의 독립적인 전력값(W)입니다(예: 126 / 186). /는 두 측정값의 구분이며 비율이나 합계가 아닙니다. 미지원·오래된 값은 --로 표시합니다.
- RDP: Windows PC를 고르고 RDP를 누릅니다. Linux 기기는 목록에만 나오며 RCM 에이전트와 RDP가 없습니다.
- 아래 줄에 Cleanup, Fit Screen, Logs, Settings가 있습니다.

3. 노드 목록은 Tailscale에서 옵니다
- PC 추가는 같은 tailnet에 로그인하는 것으로, 제거는 Tailscale 관리 콘솔에서 기기를 지우는 것으로 합니다. 모든 RCM이 약 {poll}초 안에 따라가며 PC끼리 따로 보낼 것은 없습니다.
- 기본값은 Windows와 Linux 기기입니다. Settings > Network > Device types에서 범위를 바꿉니다.
- Settings > Nodes & RDP에서는 이름 바꾸기, RDP 계정·포트 지정, 이 PC에서 숨기기만 합니다.
- Tailscale이 꺼져 있으면 마지막으로 알던 목록을 계속 보여주고 그 사실을 표시합니다.

4. RDP와 자격 증명
- HOST\\user 같은 명시적인 로컬 계정을 설정합니다. Windows Hello PIN은 RDP 비밀번호가 아닙니다.
- 저장된 TERMSRV 자격 증명의 사용자명이 설정된 RDP 계정과 일치할 때만 재사용합니다.

5. Settings
- General: 이 PC의 Tailscale IP(auto), 로그인 시 실행, 화면 배율.
- Network: 갱신 주기, 기기 종류, 방화벽 확인.
- Monitoring: 온도·사용률 경고 기준.
- Nodes & RDP: 표시 이름, RDP 계정·포트, 숨기기.
- Cleanup: 프로세스 정리 시간 설정.

6. PC 추가
- Tailscale을 설치하고 같은 tailnet에 로그인합니다. Windows를 다시 설치할 때는 같은 Tailscale 기기를 유지해야 IP가 그대로입니다.
- 그 PC에 Tailscale을 설치한 뒤 RCM 설치 파일의 Install.cmd를 실행합니다.
- Settings > Network > Check firewall을 눌러 Tailscale 어댑터에 포트 {rcm_port}를 엽니다.
- 그 PC로 RDP하려면 원격 데스크톱을 켜고 Settings > Nodes & RDP에서 RDP 계정을 지정합니다.

7. 모니터링과 문제 해결
- 오래된 값(◐)은 그 PC의 에이전트가 갱신을 멈췄다는 뜻입니다. 그 PC에서 RCM을 다시 시작합니다.
- Tailscale에서는 온라인인데 지표가 없는 Windows PC는 RCM이 꺼져 있거나 방화벽 규칙이 없습니다.
- Logs > Trouble은 경고마다 당시 상태를 남깁니다. Copy Diag는 현재 상태를 복사합니다.

8. 안전
- 포트 {rcm_port}는 신뢰하는 tailnet에만 열어 둡니다.
- 항목 설치와 원격 작업은 이 PC와 controller_ips 설정에 적은 IP에서 온 요청만 받습니다. 이 목록은 처음에 비어 있습니다.

9. 프로세스 정리
- Cleanup은 이 PC만 검사합니다. 특별한 진단이 아니면 권장 시간 기본값을 유지합니다.
- 후보는 직접 검토합니다. RCM은 종료 전에 정확한 프로세스 정체를 다시 확인하며, 제외한 항목은 계속 제외됩니다.

10. Setup 탭과 AI 도우미
- Setup(Nodes 옆 탭)은 apps.json의 항목이 PC마다 설치돼 있는지 보여줍니다: ✔ OK 설치됨, ☐ missing 미설치, ⚠ check 확인 필요, - n/a 해당 없음. 칸을 누르면 자세한 내용이 나옵니다.
- 설치: ☐ missing 칸을 누르면 그 PC에 그 항목을 바로 설치합니다. PC 이름이나 항목 이름(또는 Install all missing)을 누르면 확인 한 번 뒤 빠진 곳 모두에 설치합니다. 칸을 오른쪽 클릭하면 Remove, Re-check, Show log가 있습니다. 다른 PC에는 이 PC가 그 PC의 controller_ips에 있을 때만 설치됩니다.
- 각 RCM은 시작할 때, 탭을 열 때, 10분마다 자기 PC를 검사합니다.
- /apps와 /apps/fleet는 Setup 표를 JSON으로 돌려줍니다. 모두 읽기 전용입니다.
""",
    "日本語": """\
RCM ヘルプ
==========

この PC
{host} · {local_ip}  |  RCM エージェントポート: {rcm_port}  |  デバイス一覧: Tailscale

1. クイックスタート
- RCM は tailnet 上のすべての PC とその状態を表示し、RDP を開きます。Ray や計算ジョブは実行しません。
- CPU 温度・電力、ファイアウォール確認、プロセスクリーンアップが動作するよう、各 Windows PC で RCM を管理者として実行します。
- 各 Windows PC はポート {rcm_port} で小さな RCM エージェントを実行します。他の PC はそこからメトリクスを読み取ります。

2. メイン画面
- Fleet: 一覧のデバイスのうちオンラインの PC 数、平均 CPU、最も高温の CPU、合計 RAM、ネットワーク通信量です。
- Agents: メトリクスを返した Windows PC の数です。応答がない場合、その PC で RCM が動いていないか、ファイアウォール規則がありません。
- ノード行: ● オンライン、○ オフライン、◐ 古い値。オフラインの行には、Tailscale が最後にデバイスを確認してからの経過時間が表示されます。
- 使用率: C/G% は CPU 使用率で、/ の後は GPU 使用率(%)です(例: 37/85)。内蔵グラフィックスも表示します。
- 温度: Tmp は CPU 温度で、/ の後は NVIDIA グラフィックカードの温度(°C)です(例: 52/71°)。カードのない PC は CPU のみ表示します。
- 電力: CPU/GPU W は CPU と NVIDIA GPU の各パッケージ電力(W)です(例: 126 / 186)。/ は独立した測定値の区切りで、比率や合計ではありません。取得不能・古い値は -- です。
- RDP: Windows PC を選んで RDP を押します。Linux デバイスは一覧に表示されますが、RCM エージェントも RDP もありません。
- 下段に Cleanup、Fit Screen、Logs、Settings があります。

3. ノード一覧は Tailscale から取得します
- PC の追加は同じ tailnet へのサインインで、削除は Tailscale 管理コンソールでのデバイス削除で行います。すべての RCM が約 {poll} 秒以内に反映し、PC 間で送るものはありません。
- 既定では Windows と Linux のデバイスが表示されます。Settings > Network > Device types で範囲を変更できます。
- Settings > Nodes & RDP では、名前の変更、RDP アカウントとポートの設定、この PC での非表示のみを行います。
- Tailscale が動いていない場合、RCM は最後に確認した一覧を表示し続け、その旨を示します。

4. RDP と資格情報
- HOST\\userのような明示的なlocal accountを設定します。Windows Hello PINはRDP passwordではありません。
- 保存済みTERMSRV credentialは、usernameが設定済みRDP accountと一致する場合だけ再利用します。

5. Settings
- General: この PC の Tailscale IP (auto)、サインイン時の起動、表示スケーリング。
- Network: 更新間隔、デバイスの種類、ファイアウォール確認。
- Monitoring: 温度と使用率のしきい値。
- Nodes & RDP: 表示名、RDP アカウントとポート、デバイスの非表示。
- Cleanup: プロセスクリーンアップのタイミング。

6. PC の追加
- Tailscale をインストールし、同じ tailnet にサインインします。Windows を再インストールするときは、同じ Tailscale デバイスを維持すると IP が変わりません。
- その PC に Tailscale を入れた後、RCM パッケージの Install.cmd を実行します。
- Settings > Network > Check firewall を押して、Tailscale アダプターでポート {rcm_port} を開きます。
- その PC に RDP 接続するには、その PC でリモート デスクトップを有効にし、Settings > Nodes & RDP で RDP アカウントを設定します。

7. 監視とトラブルシューティング
- 古い値 (◐) は、その PC のエージェントが更新を停止したことを示します。その PC で RCM を再起動します。
- Tailscale ではオンラインなのにメトリクスがない Windows PC は、RCM が動いていないか、ファイアウォール規則がありません。
- Logs > Trouble は警告ごとにフリートのスナップショットを保存します。Copy Diag は現在の状態をコピーします。

8. 安全
- ポート {rcm_port} は信頼できる tailnet 内に限定します。
- インストールとリモートタスクは、この PC と controller_ips に書いた IP からの要求だけを受け付けます。この一覧は最初は空です。

9. プロセスクリーンアップ
- Cleanup はこの PC のみをスキャンします。特別な診断でない限り、推奨のタイミング既定値のままにします。
- 候補は手動で確認します。RCM は終了前にプロセスの正確な識別情報を再検証し、無視した識別情報は除外されたままになります。

10. Setup タブと AI 向けヘルパー
- Setup（Nodes の隣のタブ）は、apps.json の各項目が PC ごとにインストール済みかを表示します: ✔ OK、☐ missing、⚠ check、- n/a。セルをクリックすると詳細が出ます。
- インストール: ☐ missing のセルをクリックすると、その PC にその項目をすぐインストールします。PC 名や項目名(または Install all missing)をクリックすると、確認 1 回の後に未インストールの所すべてへインストールします。右クリックで Remove、Re-check、Show log。他の PC へは、この PC がその PC の controller_ips にある場合のみインストールされます。
- 各 RCM は起動時、タブを開いた時、10 分ごとに自分の PC を確認します。
- /apps と /apps/fleet は Setup 表を JSON で返します。すべて読み取り専用です。
""",
    "Español": """\
AYUDA DE RCM
============

Este PC
{host} en {local_ip}  |  Puerto del agente RCM: {rcm_port}  |  Lista de dispositivos: Tailscale

1. Inicio rápido
- RCM muestra todos los PC de tu tailnet y su estado, y abre RDP. No ejecuta Ray ni trabajos de cómputo.
- Ejecuta RCM como administrador en cada PC Windows para que funcionen la temperatura y potencia de CPU, la comprobación del firewall y la limpieza de procesos.
- Cada PC Windows ejecuta un pequeño agente RCM en el puerto {rcm_port}. Los demás PC leen sus métricas desde ahí.

2. Ventana principal
- Fleet: PC en línea del total de dispositivos listados, CPU media, la CPU más caliente, RAM total y tráfico de red.
- Agents: cuántos PC Windows respondieron con métricas. Un agente sin respuesta significa que RCM no se está ejecutando allí o que falta su regla de firewall.
- Filas de nodos: ● en línea, ○ sin conexión, ◐ valores antiguos. Una fila sin conexión muestra cuánto hace que Tailscale vio el dispositivo por última vez.
- Uso: C/G% es la CPU y, tras la barra, la GPU en %, por ejemplo 37/85. También cuenta la gráfica integrada.
- Temperatura: Tmp es la CPU y, tras la barra, la tarjeta gráfica NVIDIA en °C, por ejemplo 52/71°. Un PC sin esa tarjeta muestra solo la CPU.
- Potencia: CPU/GPU W muestra las lecturas independientes del paquete CPU y del paquete GPU NVIDIA en vatios, por ejemplo 126 / 186. La barra separa dos lecturas; no es una proporción ni un total. Los datos ausentes o antiguos muestran --.
- RDP: selecciona un PC Windows y pulsa RDP. Los dispositivos Linux aparecen en la lista, pero no tienen agente RCM ni RDP.
- Cleanup, Fit Screen, Logs y Settings están en la fila inferior.

3. La lista de nodos viene de Tailscale
- Para añadir un PC, inicia sesión con él en la misma tailnet. Para quitarlo, elimínalo en la consola de administración de Tailscale. Todos los RCM se actualizan en unos {poll} segundos; no se envía nada entre los PC.
- Por defecto se listan los dispositivos Windows y Linux. Settings > Network > Device types reduce o amplía la lista.
- Settings > Nodes & RDP solo cambia el nombre de un dispositivo, define su cuenta y puerto RDP, o lo oculta en este PC.
- Si Tailscale no está en ejecución, RCM sigue mostrando la última lista conocida y lo indica.

4. RDP y credenciales
- Configure una cuenta local explícita como HOST\\usuario. El PIN de Windows Hello no es una contraseña RDP.
- Una credencial TERMSRV guardada solo se reutiliza si su username coincide con la cuenta RDP configurada.

5. Settings
- General: la IP de Tailscale de este PC (auto), inicio al iniciar sesión y escala de pantalla.
- Network: intervalos de actualización, tipos de dispositivo y comprobación del firewall.
- Monitoring: umbrales de temperatura y uso.
- Nodes & RDP: nombres visibles, cuentas y puertos RDP, y ocultación de dispositivos.
- Cleanup: tiempos de la limpieza de procesos.

6. Añadir un PC
- Instala Tailscale e inicia sesión en la misma tailnet. Al reinstalar Windows, conserva el mismo dispositivo de Tailscale para que su IP no cambie.
- Después de instalar Tailscale en ese PC, ejecuta allí Install.cmd del paquete de RCM.
- Pulsa Settings > Network > Check firewall para abrir el puerto {rcm_port} en el adaptador de Tailscale.
- Para conectarte por RDP a ese PC, activa allí el Escritorio remoto y define su cuenta RDP en Settings > Nodes & RDP.

7. Supervisión y solución de problemas
- Los valores antiguos (◐) indican que el agente de ese PC dejó de actualizarse. Reinicia RCM en ese PC.
- Un PC Windows que está en línea en Tailscale pero no muestra métricas no está ejecutando RCM o le falta la regla de firewall.
- Logs > Trouble guarda cada aviso con una instantánea de la flota. Copy Diag copia el estado actual.

8. Seguridad
- Limita el puerto {rcm_port} a la tailnet de confianza.
- Las instalaciones y tareas remotas solo se aceptan desde este PC y desde las IP de controller_ips. Esa lista está vacía al principio.

9. Limpieza de procesos
- Cleanup solo analiza este PC. Mantén los tiempos recomendados por defecto salvo para diagnosticar un caso especial.
- Revisa los candidatos manualmente. RCM vuelve a validar la identidad exacta del proceso antes de finalizarlo; las identidades ignoradas siguen excluidas.

10. Pestaña Setup y ayudas para agentes de IA
- Setup (la pestaña junto a Nodes) muestra en qué PC está instalado cada elemento de apps.json: ✔ OK, ☐ missing, ⚠ check, - n/a. Haz clic en una celda para ver detalles.
- Instalar: haz clic en una celda ☐ missing para instalar ese elemento en ese PC al instante. Haz clic en el nombre de un PC o de un elemento (o en Install all missing) para instalar donde falte tras una confirmación. Clic derecho en una celda: Remove, Re-check y Show log. Otro PC solo instala si este PC está en su controller_ips.
- Cada RCM comprueba su propio PC al iniciar, al abrir la pestaña y cada 10 minutos.
- /apps y /apps/fleet devuelven la tabla Setup en JSON. Todo esto es de solo lectura.
""",
    "中文": """\
RCM 帮助
========

本机
{host} · {local_ip}  |  RCM 代理端口: {rcm_port}  |  设备列表: Tailscale

1. 快速开始
- RCM 显示 tailnet 中的每台 PC 及其状态，并可打开 RDP。它不运行 Ray 或任何计算任务。
- 请在每台 Windows PC 上以管理员身份运行 RCM，以便 CPU 温度和功率、防火墙检查和进程清理正常工作。
- 每台 Windows PC 在端口 {rcm_port} 上运行一个小型 RCM 代理。其他 PC 从这里读取其指标。

2. 主窗口
- Fleet: 所列设备中在线的 PC 数、平均 CPU、最热的 CPU、总 RAM 和网络流量。
- Agents: 返回指标的 Windows PC 数量。代理无响应表示该 PC 未运行 RCM，或缺少防火墙规则。
- 节点行: ● 在线，○ 离线，◐ 数值已过时。离线行显示 Tailscale 上次看到该设备距今多久。
- 使用率：C/G% 是 CPU 使用率，/ 后是 GPU 使用率(%)，例如 37/85。集成显卡也会显示。
- 温度：Tmp 是 CPU 温度，/ 后是 NVIDIA 显卡温度(°C)，例如 52/71°。没有独立显卡的 PC 只显示 CPU。
- 功率：CPU/GPU W 分别显示 CPU 和 NVIDIA GPU 的独立封装功率(W)，例如 126 / 186。/ 仅分隔两个测量值，不表示比率或总功率。缺失或过时的数据显示 --。
- RDP: 选择一台 Windows PC 并点击 RDP。Linux 设备会列出，但没有 RCM 代理，也不支持 RDP。
- 底部一行有 Cleanup、Fit Screen、Logs 和 Settings。

3. 节点列表来自 Tailscale
- 添加 PC 只需将其登录到同一 tailnet；移除则在 Tailscale 管理控制台中删除该设备。所有 RCM 会在约 {poll} 秒内同步，PC 之间无需推送任何内容。
- 默认列出 Windows 和 Linux 设备。可在 Settings > Network > Device types 中缩小或扩大范围。
- Settings > Nodes & RDP 仅用于重命名设备、设置其 RDP 账户和端口，或在本机上隐藏它。
- 如果 Tailscale 未运行，RCM 会继续显示最后已知的列表并加以提示。

4. RDP 与凭据
- 配置明确的本地账户，例如 HOST\\user。Windows Hello PIN 不是 RDP 密码。
- 只有已保存 TERMSRV 凭据的 username 与配置的 RDP 账户一致时，才会复用该凭据。

5. Settings
- General: 本机的 Tailscale IP (auto)、登录时启动和显示缩放。
- Network: 刷新间隔、设备类型和防火墙检查。
- Monitoring: 温度和使用率阈值。
- Nodes & RDP: 显示名称、RDP 账户和端口，以及隐藏设备。
- Cleanup: 进程清理的时间设置。

6. 添加 PC
- 安装 Tailscale 并登录到同一 tailnet。重装 Windows 时，请保留同一个 Tailscale 设备，使其 IP 保持不变。
- 在那台 PC 上安装 Tailscale 之后，运行 RCM 安装包中的 Install.cmd。
- 点击 Settings > Network > Check firewall，在 Tailscale 适配器上开放端口 {rcm_port}。
- 要通过 RDP 连接该 PC，请在该 PC 上启用远程桌面，并在 Settings > Nodes & RDP 中设置其 RDP 账户。

7. 监控与故障排除
- 过时的数值 (◐) 表示该 PC 上的代理已停止刷新。请在该 PC 上重启 RCM。
- 在 Tailscale 中在线但没有指标的 Windows PC，要么未运行 RCM，要么缺少防火墙规则。
- Logs > Trouble 会为每条警告保存一份集群快照。Copy Diag 复制当前状态。

8. 安全
- 将端口 {rcm_port} 限制在受信任的 tailnet 内。
- 安装和远程任务只接受来自本机以及 controller_ips 中所列 IP 的请求。该列表默认为空。

9. 进程清理
- Cleanup 仅扫描本机。除非诊断特殊情况，否则请保留推荐的时间默认值。
- 请手动检查候选项。RCM 在结束进程前会重新验证其确切身份；已忽略的身份将保持排除。

10. Setup 选项卡与 AI 助手
- Setup（Nodes 旁边的选项卡）显示apps.json 中的每一项在各台 PC 上是否已安装：✔ OK、☐ missing、⚠ check、- n/a。点击单元格查看详情。
- 安装：点击 ☐ missing 单元格即可立即在该 PC 上安装该项。点击 PC 名或项目名(或 Install all missing)，确认一次后在所有缺少的地方安装。右键单元格可 Remove、Re-check、Show log。仅当本机在对方 PC 的 controller_ips 中时，对方才会安装。
- 每个 RCM 在启动时、打开选项卡时以及每 10 分钟检查本机。
- /apps 和 /apps/fleet 以 JSON 返回 Setup 表。以上全部为只读。
""",
}


def render(language: str, **values) -> str:
    return DOCUMENTS.get(language, DOCUMENTS["English"]).format(**values)
