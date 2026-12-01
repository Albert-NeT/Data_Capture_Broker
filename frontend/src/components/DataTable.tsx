import { ReactNode, useId } from "react";

interface DataTableProps {
  caption: string;
  children: ReactNode;
  maxHeightClass?: string;
}

export function DataTable({ caption, children, maxHeightClass }: DataTableProps) {
  const captionId = useId();
  return (
    <div
      tabIndex={0}
      role="region"
      aria-labelledby={captionId}
      className={`table-wrapper rounded-xl border border-gray-200 dark:border-gray-800 ${maxHeightClass ?? ""}`}
    >
      <table className="min-w-full text-left text-sm">
        <caption id={captionId} className="sr-only">
          {caption}
        </caption>
        {children}
      </table>
    </div>
  );
}
