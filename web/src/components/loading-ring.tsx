import type { CSSProperties } from "react";
import "./loading-ring.css";

// From Uiverse.io by xXJollyHAKERXx; shared by page, node and button waits.
export function LoadingRing({ size = 24, className = "", style }: { size?: number; className?: string; style?: CSSProperties }) {
    return (
        <span className={`xiaoha-loading-ring ${className}`} style={{ width: size, height: size, fontSize: size / 10, ...style }} aria-hidden="true">
            <span className="xiaoha-loading-ring-spin"><span className="xiaoha-loading-ring-core" /></span>
        </span>
    );
}
