import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// 产品自己的字体装好后在这里 import（import "@fontsource-variable/<名字>";），随项目一起打包、不连 Google Fonts——
// 国内打不开它时整页会静默退回系统字体。基座本身用系统字体栈（src/index.css 的 --font-*）。
import App from "@/App";
import "@/index.css";

const container = document.getElementById("root");

if (!container) {
  throw new Error("找不到 #root 挂载点，请检查 index.html");
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
