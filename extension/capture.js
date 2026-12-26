// Universal AI Answer - capture.js
// 「屏幕阅览」通道：必须由用户主动触发并逐次选择共享对象。
// 浏览器扩展无法静默截屏、无法控制系统级鼠标键盘 —— 这是硬边界，不做伪装。
//
// 流程：用户点按钮 → 展示权限告知 → getDisplayMedia 原生选择器 → 捕获一帧
//      → 保存预览 → 交给后端 /vision（未配置视觉模型时诚实降级）。

const UAA_CAPTURE = (() => {
  let stream = null;

  async function isAvailable() {
    return !!(navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia);
  }

  async function captureFrame() {
    if (!(await isAvailable())) {
      return { ok: false, reason: "当前浏览器不支持屏幕捕获（getDisplayMedia）" };
    }
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: 1 }, audio: false,
      });
      const track = stream.getVideoTracks()[0];
      const video = document.createElement("video");
      video.srcObject = stream;
      await video.play();
      // 等待一帧尺寸就绪
      await new Promise(resolve => {
        if (video.videoWidth) return resolve();
        video.onloadedmetadata = () => resolve();
        setTimeout(resolve, 1500);
      });

      const canvas = document.createElement("canvas");
      canvas.width = video.videoWidth || 1280;
      canvas.height = video.videoHeight || 720;
      canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
      const dataUrl = canvas.toDataURL("image/png");
      stop();
      return { ok: true, dataUrl, width: canvas.width, height: canvas.height };
    } catch (e) {
      stop();
      // 用户主动取消共享属正常行为，不算错误
      if (e && /NotAllowed|Abort|cancel/i.test(e.name || e.message || "")) {
        return { ok: false, cancelled: true, reason: "你取消了屏幕共享" };
      }
      return { ok: false, reason: `屏幕捕获失败：${e.message || e}` };
    }
  }

  function stop() {
    if (stream) {
      stream.getTracks().forEach(t => t.stop());
      stream = null;
    }
  }

  return { isAvailable, captureFrame, stop };
})();

if (typeof module !== "undefined") module.exports = UAA_CAPTURE;
