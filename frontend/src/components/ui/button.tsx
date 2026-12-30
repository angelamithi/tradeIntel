import { type VariantProps, cva } from "class-variance-authority";
import { Slot } from "radix-ui";
import type { ComponentProps } from "react";
import { cn } from "../utils";

const button = cva(
  "inline-flex min-h-10 cursor-pointer items-center justify-center gap-2 rounded-md px-4 font-semibold whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-55 [&_svg]:size-4 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        primary: "bg-teal text-white hover:bg-teal-dark",
        secondary: "border bg-white text-ink hover:bg-mist",
        danger: "bg-red text-white hover:bg-[#8f1b12]",
        ghost: "text-teal hover:bg-teal-tint",
        link: "min-h-0 px-0 text-teal underline underline-offset-3 hover:text-teal-dark",
      },
      size: { md: "", sm: "min-h-9 px-3 text-sm", icon: "size-10 px-0" },
    },
    defaultVariants: { variant: "primary", size: "md" },
  },
);

export function Button({
  className,
  variant,
  size,
  asChild,
  pending,
  children,
  disabled,
  type = "button",
  ...props
}: ComponentProps<"button"> & VariantProps<typeof button> & { asChild?: boolean; pending?: boolean }) {
  if (asChild) {
    return <Slot.Root className={cn(button({ variant, size }), className)}>{children}</Slot.Root>;
  }
  return (
    <button
      type={type}
      className={cn(button({ variant, size }), className)}
      disabled={disabled || pending}
      aria-busy={pending || undefined}
      {...props}
    >
      {children}
    </button>
  );
}
