// shadcn 官方组件从 "cn" 包取 cn（shadcn-ui/cn，clsx + tailwind-merge 的替代）；这里转出同一个，
// 让写 `import { cn } from "@/lib/utils"` 的社区组件和自己写的组件拿到的是同一个实现。
export { cn } from "cn";
