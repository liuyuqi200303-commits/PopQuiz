import { useEffect, useState } from "react";
import { getDesktopConnection, getRuntimeEnvironment } from "./api";
import type { RuntimeEnvironment } from "./api";

const modelLabel = {
  missing_key: "未配置密钥",
  untested: "已配置，尚未验证",
  available: "最近一次请求成功",
  failed: "最近一次请求失败",
  unknown: "状态未知",
};
const dockerLabel = {
  ready: "判题环境就绪",
  missing_cli: "找不到 Docker 命令",
  engine_offline: "Docker Linux 引擎未启动",
  missing_image: "缺少判题镜像",
  unknown: "无法确认判题环境",
};

export function RuntimeStatus({ connected, closed, codePractice, shared = false }: {
  connected: boolean; closed: boolean; codePractice: boolean; shared?: boolean;
}) {
  const [model, setModel] = useState<RuntimeEnvironment["model"] | null>(null);
  const [docker, setDocker] = useState<RuntimeEnvironment["docker"]>(null);
  const [checking, setChecking] = useState(false);
  const [deviceConnected, setDeviceConnected] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  const [checkNumber, setCheckNumber] = useState(0);

  useEffect(() => {
    if (!connected) {
      setModel(null);
      setDocker(null);
      setChecking(false);
      setDeviceConnected(null);
      setError("");
      return;
    }
    const controller = new AbortController();
    let timer: number;
    setChecking(true);
    setDocker(null);

    async function refresh(checkDocker: boolean) {
      try {
        const [result, device] = await Promise.all([
          getRuntimeEnvironment(checkDocker, controller.signal),
          shared ? getDesktopConnection(controller.signal) : Promise.resolve(null),
        ]);
        if (controller.signal.aborted) return;
        setModel(result.model);
        setDeviceConnected(device);
        if (checkDocker) setDocker(result.docker);
        setError("");
      } catch (cause) {
        if (controller.signal.aborted) return;
        setError(cause instanceof Error ? cause.message : "未能读取运行环境。");
      } finally {
        if (!controller.signal.aborted) {
          setChecking(false);
          timer = window.setTimeout(() => void refresh(false), 5000);
        }
      }
    }

    void refresh(codePractice);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [connected, codePractice, checkNumber, shared]);

  const summary = closed ? "PopQuiz 后台已退出" : !connected ? "等待连接 PopQuiz 后台" :
    error ? "未能读取运行环境" :
    deviceConnected === false ? "当前账号的桌面端未连接" :
    codePractice ? (docker ? dockerLabel[docker.status] : checking ? "正在检查判题环境" : "判题环境待检查") :
    model?.status === "missing_key" ? "AI 练习需要配置模型密钥" :
    model?.status === "failed" ? "最近一次模型请求失败" : shared ? "已连接共享站点" : "PopQuiz 后台已连接";

  return <section className="runtime" aria-label="运行环境">
    <h3>运行环境</h3>
    <p className="runtime-summary" role="status">{summary}</p>
    {!connected && <p className="runtime-detail">{shared ? "请检查站点连接。" : <>
      双击桌面的 PopQuiz 快捷方式重新启动。没有快捷方式时，双击程序目录里的 <code>PopQuiz.exe</code>。
      源码版请双击 <code>Start PopQuiz.cmd</code>。
    </>}</p>}
    {connected && <>
      <details>
        <summary>检查详情</summary>
        <dl>
          <div><dt>{shared ? "共享站点" : "本机后台"}</dt><dd>运行中</dd></div>
          {shared && <div><dt>桌面端</dt><dd>{deviceConnected === null ? "检查中" : deviceConnected ? "已连接" : "未连接"}</dd></div>}
          <div><dt>模型</dt><dd>{model?.name || "—"}<small>{model ? modelLabel[model.status] : "读取中"}</small></dd></div>
          {codePractice && <div><dt>Python 判题</dt><dd>{docker ? dockerLabel[docker.status] : "待检查"}</dd></div>}
        </dl>
      </details>
      {model?.detail && <p className="runtime-detail">{model.detail}</p>}
      {deviceConnected === false && <p className="runtime-detail">打开桌面端并登录同一账号后才能收到弹题。</p>}
      {codePractice && docker?.detail && <p className="runtime-detail">{docker.detail}</p>}
      {error && <p className="error">{error}</p>}
      <button type="button" className="secondary" onClick={() => setCheckNumber(previous => previous + 1)}
              disabled={checking}>{checking ? "正在检查…" : "重新检查"}</button>
    </>}
  </section>;
}
