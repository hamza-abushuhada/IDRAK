"use client";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

const MD = {
  table: ({ children }: { children?: React.ReactNode }) => <div className="idrak-table"><table>{children}</table></div>,
};

export default function Markdown({ text }: { text: string }) {
  return <ReactMarkdown remarkPlugins={[remarkGfm]} components={MD}>{text}</ReactMarkdown>;
}
