import { useRef } from "react";
import { Camera, Paperclip } from "lucide-react";
import { Button, type ButtonProps } from "@/components/ui/button";

interface ScanReceiptButtonProps extends Omit<ButtonProps, "onClick" | "children"> {
  onFile: (file: File) => void;
  isScanning?: boolean;
  /** "camera" opens the phone's rear camera; "upload" opens the photo library / file picker. */
  mode?: "camera" | "upload";
  label?: string;
}

/** Picks a receipt photo. On a phone, camera mode goes straight to the rear
 * camera; on a desktop both modes open the file picker. */
export function ScanReceiptButton({
  onFile,
  isScanning = false,
  mode = "camera",
  label,
  disabled,
  ...buttonProps
}: ScanReceiptButtonProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const Icon = mode === "camera" ? Camera : Paperclip;
  const text = label ?? (mode === "camera" ? "Scan receipt" : "Attach receipt photo");

  return (
    <>
      <input
        ref={inputRef}
        type="file"
        accept="image/*"
        {...(mode === "camera" ? { capture: "environment" as const } : {})}
        className="hidden"
        aria-hidden="true"
        tabIndex={-1}
        onChange={(e) => {
          const file = e.target.files?.[0];
          // Reset so choosing the same photo again fires another change event.
          e.target.value = "";
          if (file) onFile(file);
        }}
      />
      <Button
        type="button"
        variant="outline"
        className="flex items-center gap-2"
        {...buttonProps}
        disabled={disabled || isScanning}
        onClick={() => inputRef.current?.click()}
      >
        {isScanning ? (
          <span className="h-4 w-4 rounded-full border-2 border-current border-t-transparent animate-spin" />
        ) : (
          <Icon className="h-4 w-4" />
        )}
        {isScanning ? "Reading receipt…" : text}
      </Button>
    </>
  );
}
