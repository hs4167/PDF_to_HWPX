/**
 * pi SDK 하네스: 문서 하나를 실행한다 (run.py가 문서마다 부름)
 *
 *     node agents/hslee/harness/agent.ts <config.json>
 *
 * config.json (run.py가 작업 폴더 밖 {doc}.out/에 씀)
 *     workDir           에이전트 작업 폴더 (input.pdf, page_k.png, schema.json, example.json)
 *     outDir            기록 폴더 (에이전트가 못 보는 곳)
 *     agentDir          pi 인증·모델 캐시 폴더 (agents/hslee/pi)
 *     systemPromptPath  시스템 프롬프트 파일
 *     userPrompt        사용자 메시지
 *     provider, model, thinking, tools[], timeoutSec
 *
 * 결과 (outDir)
 *     result.json              ok, stopReason, error, turns, usage, guard_blocks, seconds, model
 *     pi_events_summary.jsonl  응답별 모델·토큰·비용, 도구 호출 성공 여부
 *     session.jsonl            pi 세션 원본
 *     trajectory.html          세션을 HTML로 (브라우저로 진행 과정 확인)
 *     guard.jsonl              가드가 막은 호출
 * stdout: 진행 한 줄씩 (차례, 도구, 경로)
 */
import {
	createAgentSession,
	DefaultResourceLoader,
	ModelRuntime,
	SessionManager,
	SettingsManager,
} from "@earendil-works/pi-coding-agent";
import * as fs from "node:fs";
import * as path from "node:path";
import { createSandboxGuard } from "../extensions/sandbox_guard.ts";

interface Config {
	workDir: string;
	outDir: string;
	agentDir: string;
	systemPromptPath: string;
	userPrompt: string;
	provider: string;
	model: string;
	thinking: "off" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max";
	tools: string[];
	timeoutSec: number;
}

const usageTotal = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, cost: 0 };

function writeJson(file: string, data: unknown) {
	fs.writeFileSync(file, JSON.stringify(data, null, 2), "utf-8");
}

async function main() {
	const cfgPath = process.argv[2];
	if (!cfgPath || cfgPath === "--help") {
		console.log("사용법: node agent.ts <config.json>");
		process.exit(cfgPath ? 0 : 2);
	}
	const cfg = JSON.parse(fs.readFileSync(cfgPath, "utf-8")) as Config;
	fs.mkdirSync(cfg.outDir, { recursive: true });
	const t0 = Date.now();
	const result: Record<string, unknown> = { ok: false, provider: cfg.provider, model: cfg.model };
	const finish = (extra: Record<string, unknown>) => {
		Object.assign(result, extra, { usage: usageTotal, seconds: Math.round((Date.now() - t0) / 100) / 10 });
		writeJson(path.join(cfg.outDir, "result.json"), result);
	};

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

	// 기록
	const summary = fs.createWriteStream(path.join(cfg.outDir, "pi_events_summary.jsonl"));
	const guardLog = fs.createWriteStream(path.join(cfg.outDir, "guard.jsonl"));
	let guardBlocks = 0;

	// 리소스: 확장·스킬·프롬프트 템플릿·테마·지침 파일(AGENTS.md 등) 모두 끄고, 가드만 인라인으로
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
		settingsManager: SettingsManager.inMemory({}),
	});

	let turns = 0;
	let last: { stopReason?: string; errorMessage?: string; model?: string } = {};
	const toolArgs = new Map<string, string>();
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
		} else if (ev.type === "tool_execution_start") {
			toolArgs.set(ev.toolCallId, ev.args?.path ?? "");
		} else if (ev.type === "tool_execution_end") {
			const p = toolArgs.get(ev.toolCallId) ?? "";
			summary.write(JSON.stringify({ type: "tool_execution_end", turn: turns, toolName: ev.toolName, path: p,
				isError: ev.isError, durationMs: ev.durationMs }) + "\n");
			console.log(`  #${turns} ${ev.toolName} ${p}${ev.isError ? "  (오류)" : ""}`);
		}
	});

	let timedOut = false;
	const timer = setTimeout(() => {
		timedOut = true;
		console.log(`  시간 초과 (${cfg.timeoutSec}초) → 중단`);
		void session.abort();
	}, cfg.timeoutSec * 1000);

	let error: string | undefined;
	try {
		await session.prompt(cfg.userPrompt);
	} catch (e) {
		error = e instanceof Error ? e.message : String(e);
	} finally {
		clearTimeout(timer);
	}

	// 세션 원본·HTML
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

	const stopReason = timedOut ? "timeout" : last.stopReason;
	error = error ?? (stopReason === "error" ? last.errorMessage : undefined);
	finish({
		ok: !error && !timedOut,
		stopReason,
		error,
		turns,
		guard_blocks: guardBlocks,
		responseModel: last.model,
	});
}

main().catch((e) => {
	console.error(e);
	process.exit(1);
});
