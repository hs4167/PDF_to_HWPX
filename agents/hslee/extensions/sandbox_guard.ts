/**
 * 작업 폴더 밖 접근 차단 (harness/agent.ts가 인라인 확장으로 불러옴)
 *
 * - 허용 도구(allowed) 외 호출은 막는다
 * - 경로 인자(path 등)는 작업 폴더(root) 안으로 풀릴 때만 허용 (.., 절대 경로, ~, 심볼릭 링크 모두 실제 경로로 확인)
 * - 막을 때마다 onBlock을 불러 하네스가 집계·기록한다
 *
 * 프로세스 자체를 가두는 것은 아니다 (pi 문서 security.md). bash를 열면 OS 격리를 함께 쓴다.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

const PATH_KEYS = ["path", "file_path", "filePath", "paths", "cwd", "dir", "directory"];

export interface GuardOptions {
	root: string;
	allowed: string[];
	onBlock?: (toolName: string, input: unknown, reason: string) => void;
}

function realish(p: string): string {
	// 없는 파일(새로 쓰기)은 가장 가까운 기존 상위 폴더의 실제 경로 + 나머지
	let cur = p;
	const rest: string[] = [];
	while (!fs.existsSync(cur)) {
		const parent = path.dirname(cur);
		if (parent === cur) break;
		rest.unshift(path.basename(cur));
		cur = parent;
	}
	return path.join(fs.realpathSync(cur), ...rest);
}

export function isInside(root: string, raw: string): boolean {
	let p = raw.trim().replace(/^@/, "");
	if (p === "~" || p.startsWith("~/")) p = path.join(os.homedir(), p.slice(1));
	const abs = realish(path.resolve(root, p));
	return abs === root || abs.startsWith(root + path.sep);
}

export function createSandboxGuard(opts: GuardOptions) {
	const root = fs.realpathSync(opts.root);
	const allowed = new Set(opts.allowed);
	return (pi: ExtensionAPI) => {
		pi.on("tool_call", async (event) => {
			const deny = (reason: string) => {
				opts.onBlock?.(event.toolName, event.input, reason);
				return { block: true, reason };
			};
			if (!allowed.has(event.toolName)) return deny(`허용되지 않은 도구: ${event.toolName}`);
			const input = (event.input ?? {}) as Record<string, unknown>;
			for (const k of PATH_KEYS) {
				const v = input[k];
				for (const p of Array.isArray(v) ? v : v === undefined ? [] : [v]) {
					if (typeof p !== "string" || !isInside(root, p)) {
						return deny(`작업 폴더 밖 경로: ${String(p)} (현재 폴더의 파일만 쓸 수 있음)`);
					}
				}
			}
			return undefined;
		});
	};
}
