/**
 * pi SDK 하네스: 문서 하나를 처음부터 끝까지 실행한다 (run.py가 문서마다 부름)
 *
 *     node agents/hslee/harness/agent.ts <config.json>
 *
 * 고정 순서 (LLM이 부르거나 건너뛸 수 없음)
 *     1. 준비      python pipeline.py prepare  → 작업 폴더 (input.pdf, page_k.png, schema.json, example.json)
 *     2. LLM 실행  session.prompt()            → 에이전트가 read·write·edit (+ MCP 도구 check_ir)로 ir.json 작성
 *     3. 변환      python pipeline.py convert  → 그림 잘라 넣기 + ir2hwpx → pred/{doc}.hwpx (LLM이 어떻게 끝나든 항상)
 *     4. 기록      각 단계를 세션에 [pipeline:*] 메시지로 남겨 trajectory.html에서 함께 보이게 함
 *
 * config.json (run.py가 작업 폴더 밖 {doc}.out/에 씀)
 *     doc, inputPdf, workDir, outDir, predPath, dpi
 *     python, pipelineScript        고정 단계를 실행할 Python과 pipeline.py
 *     mcpServer                     모델용 도구 MCP 서버(mcp/server.py). 없으면 MCP 안 씀. 도구 이름은 mcp__hwpx__<도구>
 *     agentDir                      pi 인증·모델 캐시 폴더 (agents/hslee/pi)
 *     systemPromptPath, provider, model, thinking, tools[], timeoutSec
 *
 * 결과 (outDir): result.json, pi_events_summary.jsonl, guard.jsonl, session.jsonl, trajectory.html
 * stdout: 진행 한 줄씩
 */
import {
	createAgentSession,
	createMcpExtension,
	DefaultResourceLoader,
	type ExtensionAPI,
	ModelRuntime,
	SessionManager,
	SettingsManager,
} from "@earendil-works/pi-coding-agent";
import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";
import { Agent, fetch as undiciFetch, setGlobalDispatcher } from "undici";
import { createSandboxGuard } from "../extensions/sandbox_guard.ts";

interface Config {
	doc: string;
	inputPdf: string;
	workDir: string;
	outDir: string;
	predPath: string;
	dpi: number;
	python: string;
	pipelineScript: string;
	mcpServer?: string;
	agentDir: string;
	systemPromptPath: string;
	provider: string;
	model: string;
	thinking: "off" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max";
	tools: string[];
	timeoutSec: number;
	retries?: number;
	draft?: boolean;
	pagePx?: number;
	maxRequestKb?: number;
}

/** 모델 요청 하나를 limit 바이트 아래로: 마지막 이미지만 남기고 앞 이미지를 글로 바꾸고, 그래도 크면 오래된 도구 결과·긴 글부터
 * 생략 표시로 바꿈 (학교 프록시가 1MB 넘는 요청을 413으로 거절). 세션 기록은 그대로이고 보내는 요청만 바꿈. 바꾼 내용을 돌려줌 */
function shrinkPayload(payload: any, limit: number, maxImages = Infinity): { before: number; after: number; images: number; texts: number } {
	const size = () => Buffer.byteLength(JSON.stringify(payload));
	const before = size();
	let images = 0, texts = 0;
	const msgs: any[] = Array.isArray(payload?.messages) ? payload.messages : [];
	const imgRefs: { arr: any[]; i: number }[] = [];
	for (const m of msgs) {
		if (Array.isArray(m.content)) m.content.forEach((part: any, i: number) => {
			if (part && (part.type === "image_url" || part.type === "image")) imgRefs.push({ arr: m.content, i });
		});
	}
	// 이미지 개수 제한 (서버 --limit-mm-per-prompt): 최근 maxImages장만
	const omit = "(앞 차례에서 본 이미지: 요청 크기 제한으로 생략. 다시 보려면 read)";
	const over = Math.max(0, imgRefs.length - maxImages);
	for (const r of imgRefs.slice(0, over)) { r.arr[r.i] = { type: "text", text: omit }; images++; }
	if (size() <= limit || !msgs.length) return { before, after: size(), images, texts };
	for (const r of imgRefs.slice(over, -1)) {
		r.arr[r.i] = { type: "text", text: omit };
		images++;
	}
	const keepTail = 4;                       // 마지막 몇 메시지는 그대로
	for (let k = 1; k < msgs.length - keepTail && size() > limit; k++) {
		const m = msgs[k];
		if (m.role === "system" || m.role === "assistant") continue;
		const note = "(앞 차례 결과: 요청 크기 제한으로 생략. 필요하면 다시 read)";
		if (typeof m.content === "string" && m.content.length > 1500) { m.content = note; texts++; }
		else if (Array.isArray(m.content)) m.content.forEach((part: any, i: number) => {
			if (part?.type === "text" && (part.text ?? "").length > 1500) { m.content[i] = { type: "text", text: note }; texts++; }
			if (part && (part.type === "image_url" || part.type === "image")) { m.content[i] = { type: "text", text: note }; images++; }
		});
	}
	return { before, after: size(), images, texts };
}

const usageTotal = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, cost: 0 };
const MAX_SAME_TOOL_ERRORS = 10;                    // 같은 도구 오류가 연속 이만큼이면 중단 (끝없는 반복 방지)
const steps: Record<string, number> = {};          // 단계별 초

function writeJson(file: string, data: unknown) {
	fs.writeFileSync(file, JSON.stringify(data, null, 2), "utf-8");
}

/** 고정 단계: pipeline.py 하위 명령을 실행하고 stdout의 JSON을 돌려줌 */
function runPipeline(cfg: Config, name: string, args: string[]): any {
	const t = Date.now();
	const p = spawnSync(cfg.python, [cfg.pipelineScript, name, ...args], { encoding: "utf-8", maxBuffer: 64 << 20 });
	steps[name] = Math.round((Date.now() - t) / 100) / 10;
	if (p.stderr?.trim()) fs.appendFileSync(path.join(cfg.outDir, "pipeline_stderr.txt"), `[${name}]\n${p.stderr}\n`);
	const line = (p.stdout ?? "").trim().split("\n").pop() ?? "";
	try {
		return JSON.parse(line);
	} catch {
		return { ok: false, error: `pipeline ${name} 실패 (exit ${p.status}): ${(p.stderr ?? "").trim().split("\n").pop()}` };
	}
}

function prepareText(prep: any): string {
	if (!prep.ok) return `**준비 실패**: ${prep.error}`;
	return [
		"작업 폴더 준비 (고정 단계, LLM 아님)",
		`- 입력: \`${prep.input}\`, ${prep.pages}쪽, ${prep.page_mm[0]} × ${prep.page_mm[1]} mm`,
		`- 쪽 이미지: ${Array.from({ length: prep.pages }, (_, i) => `\`page_${i + 1}.png\``).join(", ")} (${prep.dpi} DPI)`,
		`- 폴더: ${prep.files.map((f: string) => `\`${f}\``).join(", ")}`,
		...(prep.page_json ?? []).map((c: any) =>
			`- \`page_${c.page}.json\`: 줄 ${c.lines}, 글자 조각 ${c.spans}, 선·면 ${c.drawings}, 그림 ${c.images} (${c.kb} KB)`),
	].join("\n");
}

function convertText(conv: any, doc: string): string {
	if (conv.ok) {
		const fb = conv.fallback ? ` **LLM이 고친 ir.json은 ${conv.llm_error}** — 규칙 초안(.ir_draft.json)으로 대신 변환.` : "";
		return `변환 성공 (고정 단계): 그림 ${conv.crops}개 잘라 넣음 → \`pred/${doc}.hwpx\` (${Math.round(conv.bytes / 1024)} KB).${fb}`;
	}
	const errs: string[] = conv.errors ?? [];
	const shown = errs.slice(0, 30).map((e) => e.length > 300 ? e.slice(0, 300) + " …" : e);
	return [
		`**변환 실패** (고정 단계): ${conv.error}`,
		...(shown.length ? ["", "```", ...shown, ...(errs.length > 30 ? [`… 외 ${errs.length - 30}개`] : []), "```"] : []),
	].join("\n");
}

function summaryText(r: any): string {
	const u = r.usage;
	return [
		"| 단계 | 초 |", "|---|---|",
		...Object.entries(steps).map(([k, v]) => `| ${k} | ${v} |`),
		"",
		`- LLM: ${r.turns}차례, 종료 이유 \`${r.stopReason}\`${r.agentError ? `, 오류: ${r.agentError}` : ""}`,
		`- 토큰: 입력 ${u.input}, 출력 ${u.output}, 캐시 읽기 ${u.cacheRead}, 캐시 쓰기 ${u.cacheWrite} · 비용 $${u.cost.toFixed(4)}`,
		`- 가드 차단: ${r.guard_blocks}`,
		`- 결과: ${r.ok ? "성공" : "실패"}`,
	].join("\n");
}

async function main() {
	const cfgPath = process.argv[2];
	if (!cfgPath || cfgPath === "--help") {
		console.log("사용법: node agent.ts <config.json>");
		process.exit(cfgPath ? 0 : 2);
	}
	const cfg = JSON.parse(fs.readFileSync(cfgPath, "utf-8")) as Config;
	fs.mkdirSync(cfg.outDir, { recursive: true });
	// 응답 헤더·본문 대기 제한 끔 (Node fetch 기본 5분). 직접 띄운 서버 모델은 긴 입력에서 첫 토큰까지 5분을 넘길 수 있음.
	// SDK는 pi CLI처럼 디스패처를 설정하지 않으므로 여기서 설정. 문서 전체 시간 제한은 timeoutSec으로 관리
	setGlobalDispatcher(new Agent({ headersTimeout: 0, bodyTimeout: 0 }));
	globalThis.fetch = undiciFetch as unknown as typeof fetch;
	const t0 = Date.now();
	const result: Record<string, any> = { ok: false, doc: cfg.doc, provider: cfg.provider, model: cfg.model };
	const finish = (extra: Record<string, unknown>) => {
		Object.assign(result, extra, { usage: usageTotal, steps, seconds: Math.round((Date.now() - t0) / 100) / 10 });
		writeJson(path.join(cfg.outDir, "result.json"), result);
	};

	// 1. 준비 (세션보다 먼저: 가드가 작업 폴더를 기준으로 삼으므로)
	console.log("  [pipeline] prepare");
	const prep = runPipeline(cfg, "prepare", ["--input", cfg.inputPdf, "--work", cfg.workDir, "--dpi", String(cfg.dpi),
		...(cfg.mcpServer ? ["--check-tool"] : []), ...(cfg.tools.includes("mcp__hwpx__compare_pdf") ? ["--compare-tool"] : []),
		...(cfg.tools.includes("mcp__hwpx__render_pdf") ? ["--render-tool"] : []),
		...(cfg.draft ? ["--draft"] : []),
		...(cfg.pagePx ? ["--page-px", String(cfg.pagePx)] : [])]);
	result.prepare = { ...prep, user_prompt: undefined };
	if (!prep.ok) {
		finish({ error: `준비 실패: ${prep.error}` });
		process.exit(1);
	}

	// 모델: agents/hslee/pi 아래 인증·모델 캐시만 씀 (API 키는 환경 변수)
	const modelRuntime = await ModelRuntime.create({
		authPath: path.join(cfg.agentDir, "auth.json"),
		modelsPath: path.join(cfg.agentDir, "models.json"),
		modelsStorePath: path.join(cfg.agentDir, "models-store.json"),
	});
	const model = modelRuntime.getModel(cfg.provider, cfg.model);
	if (!model) {
		finish({ error: `모델 없음: ${cfg.provider}/${cfg.model} (pi --list-models 로 이름 확인)` });
		console.error(result.error);
		process.exit(1);
	}

	const summary = fs.createWriteStream(path.join(cfg.outDir, "pi_events_summary.jsonl"));
	const guardLog = fs.createWriteStream(path.join(cfg.outDir, "guard.jsonl"));
	let guardBlocks = 0;

	// 리소스: 확장·스킬·프롬프트 템플릿·테마·지침 파일(AGENTS.md 등) 모두 끄고, 가드와 기록용 확장만 인라인으로
	let piApi: ExtensionAPI | undefined;
	const systemPrompt = fs.readFileSync(cfg.systemPromptPath, "utf-8");
	const resourceLoader = new DefaultResourceLoader({
		cwd: cfg.workDir,
		agentDir: cfg.agentDir,
		noExtensions: true,
		noSkills: true,
		noPromptTemplates: true,
		noThemes: true,
		noContextFiles: true,
		systemPromptOverride: () => systemPrompt,
		appendSystemPromptOverride: () => [],
		extensionFactories: [
			createSandboxGuard({
				root: cfg.workDir,
				allowed: cfg.tools,
				onBlock: (toolName, input, reason) => {
					guardBlocks++;
					guardLog.write(JSON.stringify({ toolName, input, reason }) + "\n");
					console.log(`  [guard] ${toolName} → ${reason}`);
				},
			}),
			(pi: ExtensionAPI) => {
				piApi = pi;                            // 고정 단계 기록을 세션에 남길 때 씀
			},
			// 요청 크기 제한 (--max-request-kb): 보내기 직전 payload를 줄이고 크기를 기록
			(pi: ExtensionAPI) => {
				const sizeLog = fs.createWriteStream(path.join(cfg.outDir, "request_sizes.jsonl"));
				pi.on("before_provider_request", (event: any) => {
					const limit = cfg.maxRequestKb ? cfg.maxRequestKb * 1024 : Infinity;
					const r = shrinkPayload(event.payload, limit, cfg.maxRequestKb ? 4 : Infinity);
					sizeLog.write(JSON.stringify({ t: new Date().toISOString(), ...r }) + "\n");
					if (r.images || r.texts) console.log(`  [요청 크기] ${Math.round(r.before / 1024)}KB → ${Math.round(r.after / 1024)}KB (이미지 ${r.images}개·결과 ${r.texts}개 생략)`);
					return r.before === r.after ? undefined : event.payload;
				});
			},
			// 모델용 도구: MCP 서버 하나만 (mcp.json 같은 전역·프로젝트 설정은 읽지 않음)
			...(cfg.mcpServer ? [
				createMcpExtension({
					loadConfig: () => ({ servers: [], errors: [] }),
					logPath: path.join(cfg.outDir, "mcp.log"),
					startupWaitMs: 30000,
				}),
				(pi: ExtensionAPI) => {
					pi.registerMcpServer("hwpx", {
						command: cfg.python,
						args: [cfg.mcpServer!, "--workdir", cfg.workDir],
						exposure: "direct",
						timeout: 300,                      // 요청당 초 (기본 60). render_pdf는 한글 켜기 + 동시 실행 대기로 60초를 넘김
						description: "ir.json을 HWPX로 변환할 수 있는지 검사 (check_ir)",
					});
				},
			] : []),
		],
	});
	await resourceLoader.reload();

	const { session } = await createAgentSession({
		cwd: cfg.workDir,
		agentDir: cfg.agentDir,
		model,
		thinkingLevel: cfg.thinking,
		modelRuntime,
		resourceLoader,
		tools: cfg.tools,
		sessionManager: SessionManager.create(cfg.workDir, path.join(cfg.outDir, "session")),
		// 무료 모델은 일시 한도 초과(429)가 잦아 기본(3번, 2초부터)보다 끈기 있게 재시도: 8번, 10초부터 두 배, 한 번에 최대 2분
		settingsManager: SettingsManager.inMemory({
			retry: { enabled: true, maxRetries: cfg.retries ?? 8, baseDelayMs: 10000, maxAgentDelayMs: 120000 },
			// 응답 대기 제한 끔 (기본 5분). 직접 띄운 서버 모델은 긴 입력에서 첫 응답까지 5분을 넘기고, 프록시가 스트림을 모아
			// 보내면 그동안 데이터가 오지 않음. 문서 전체 시간 제한은 timeoutSec으로 하네스가 관리
			httpIdleTimeoutMs: 0,
		}),
	});
	await session.bindExtensions({});

	/** 고정 단계 기록: 세션에 custom message로 남김 (턴을 일으키지 않음, trajectory.html에 [pipeline:이름]으로 보임) */
	const record = async (name: string, content: string, details: unknown) => {
		await piApi!.sendMessage({ customType: `pipeline:${name}`, content, display: true, details }, { triggerTurn: false });
	};

	let turns = 0;
	let last: { stopReason?: string; errorMessage?: string; model?: string } = {};
	const toolArgs = new Map<string, string>();
	let lastErr = "";
	let sameErr = 0;
	session.subscribe((ev: any) => {
		if (ev.type === "message_end" && ev.message?.role === "assistant") {
			const m = ev.message;
			const u = m.usage ?? {};
			turns++;
			for (const k of ["input", "output", "cacheRead", "cacheWrite"] as const) usageTotal[k] += u[k] ?? 0;
			usageTotal.cost += u.cost?.total ?? 0;
			last = { stopReason: m.stopReason, errorMessage: m.errorMessage, model: m.responseModel ?? m.model };
			summary.write(JSON.stringify({ type: "message_end", turn: turns, model: m.model, usage: u,
				stopReason: m.stopReason, errorMessage: m.errorMessage, timestamp: m.timestamp }) + "\n");
		} else if (ev.type === "auto_retry_start") {
			// 모델 호출 오류(429 한도 초과 등) 재시도: 기다리는 동안 멈춘 것처럼 보이지 않게 화면에 알림
			const msg = String(ev.errorMessage ?? "").replace(/\s+/g, " ");
			const why = /429|rate.?limit/i.test(msg) ? "한도 초과(429)" : msg.slice(0, 60);
			console.log(`  [모델 오류] ${why} → ${Math.round((ev.delayMs ?? 0) / 1000)}초 뒤 재시도 (${ev.attempt}/${ev.maxAttempts})`);
			summary.write(JSON.stringify({ type: "auto_retry_start", attempt: ev.attempt, maxAttempts: ev.maxAttempts,
				delayMs: ev.delayMs, errorMessage: msg.slice(0, 300) }) + "\n");
		} else if (ev.type === "auto_retry_end" && !ev.success) {
			console.log(`  [모델 오류] 재시도를 모두 실패함: ${String(ev.finalError ?? "").slice(0, 100)}`);
		} else if (ev.type === "tool_execution_start") {
			toolArgs.set(ev.toolCallId, ev.args?.path ?? "");
		} else if (ev.type === "tool_execution_end") {
			const p = toolArgs.get(ev.toolCallId) ?? "";
			summary.write(JSON.stringify({ type: "tool_execution_end", turn: turns, toolName: ev.toolName, path: p,
				isError: ev.isError, durationMs: ev.durationMs }) + "\n");
			console.log(`  #${turns} ${ev.toolName} ${p}${ev.isError ? "  (오류)" : ""}`);
			const text = ev.isError ? `${ev.toolName}:${JSON.stringify(ev.result?.content ?? "").slice(0, 500)}` : "";
			sameErr = text && text === lastErr ? sameErr + 1 : (text ? 1 : 0);
			lastErr = text;
			if (sameErr >= MAX_SAME_TOOL_ERRORS && !looped) {
				looped = true;
				console.log(`  같은 도구 오류 ${sameErr}번 연속 → 중단`);
				void session.abort();
			}
		}
	});

	await record("prepare", prepareText(prep), result.prepare);
	console.log(`  [LLM] ${cfg.provider}/${cfg.model} 시작 (도구: ${cfg.tools.join(", ")})`);

	// 2. LLM 실행
	let timedOut = false;
	let looped = false;
	const timer = setTimeout(() => {
		timedOut = true;
		console.log(`  시간 초과 (${cfg.timeoutSec}초) → 중단`);
		void session.abort();
	}, cfg.timeoutSec * 1000);
	let agentError: string | undefined;
	const tAgent = Date.now();
	try {
		await session.prompt(prep.user_prompt);
	} catch (e) {
		agentError = e instanceof Error ? e.message : String(e);
	} finally {
		clearTimeout(timer);
		steps.agent = Math.round((Date.now() - tAgent) / 100) / 10;
	}
	const stopReason = timedOut ? "timeout" : looped ? "repeated_tool_error" : last.stopReason;
	agentError = agentError ?? (stopReason === "error" ? last.errorMessage : undefined);

	// 3. 변환 (LLM이 어떻게 끝나든 항상)
	console.log("  [pipeline] convert");
	const conv = runPipeline(cfg, "convert", ["--work", cfg.workDir, "--pred", cfg.predPath]);
	await record("convert", convertText(conv, cfg.doc), conv);

	Object.assign(result, {
		ok: !!conv.ok,
		stopReason,
		agentError,
		error: conv.ok ? undefined : (timedOut ? `시간 초과 (${cfg.timeoutSec}초), ` : looped ? `같은 도구 오류 ${MAX_SAME_TOOL_ERRORS}번 연속으로 중단, ` : "") + conv.error,
		turns,
		guard_blocks: guardBlocks,
		responseModel: last.model,
		convert: { ok: conv.ok, crops: conv.crops, error: conv.error, n_errors: conv.errors?.length ?? 0 },
	});
	result.usage = usageTotal;
	await record("summary", summaryText(result), { steps, usage: usageTotal });

	// 4. 세션 원본·HTML
	try {
		if (session.sessionFile && fs.existsSync(session.sessionFile)) {
			fs.copyFileSync(session.sessionFile, path.join(cfg.outDir, "session.jsonl"));
		}
		await session.exportToHtml(path.join(cfg.outDir, "trajectory.html"));
	} catch (e) {
		console.error(`세션 내보내기 실패: ${e instanceof Error ? e.message : e}`);
	}
	session.dispose();
	summary.end();
	guardLog.end();
	finish({});
}

// MCP 서버 연결 등이 남아 있어도 기록을 다 쓴 뒤 바로 끝냄 (남겨 두면 프로세스가 끝나지 않음)
main().then(() => process.exit(0)).catch((e) => {
	console.error(e);
	process.exit(1);
});
