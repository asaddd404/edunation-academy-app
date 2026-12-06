<script setup lang="ts">
import { isAxiosError } from "axios";
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useRoute } from "vue-router";

import {
  getEntQuestionImageUrl,
  getEntSimulation,
  getEntSimulationResult,
  submitEntSimulation,
} from "@/api/ent";
import PageContainer from "@/components/layout/PageContainer.vue";
import SmartText from "@/components/shared/SmartText.vue";
import QuestionRenderer from "@/components/test/QuestionRenderer.vue";
import BaseBadge from "@/components/ui/BaseBadge.vue";
import BaseButton from "@/components/ui/BaseButton.vue";
import { useAnswerAutosave } from "@/composables/useAnswerAutosave";
import { useExamTimer } from "@/composables/useExamTimer";
import type {
  EntQuestionStudent,
  EntSimulation,
  EntSimulationAnswerPayload,
  EntSimulationResult,
  EntSimulationResultAnswer,
} from "@/types";
import { isAnswered as isAnsweredBy } from "@/utils/answers";
import { optionLetter, scorePercent, scoreTone } from "@/utils/examOptions";
import { capitalize, pluralRu } from "@/utils/subjectTheme";

const route = useRoute();
const simulationId = Number(route.params.id);

const phase = ref<"loading" | "exam" | "result" | "error">("loading");
const errorMessage = ref("");

const exam = ref<EntSimulation | null>(null);
const result = ref<EntSimulationResult | null>(null);
const answers = reactive<Record<number, EntSimulationAnswerPayload>>({});
// Every change goes to localStorage at once and to the server in the
// background, so a reload, a crash or a dropped connection loses nothing.
const autosave = useAnswerAutosave(simulationId, answers);

function setAnswer(questionId: number, answer: EntSimulationAnswerPayload) {
  answers[questionId] = answer;
  autosave.record(questionId);
}

const AUTOSAVE_LABEL: Record<string, string> = {
  saving: "Сохраняем…",
  saved: "Ответы сохранены",
  offline: "Нет сети — ответы сохранены на устройстве",
  error: "Не удалось сохранить, пробуем ещё раз…",
};

// One question on screen at a time -- the exam is navigated through the
// number palette / arrows rather than by scrolling one long page.
const currentIndex = ref(0);

// On a phone the question chips are one sideways-scrolling row (a wrapped
// grid ate a third of the screen under the sticky bar). Keep the current
// chip in view as the student moves through the exam.
const chipRowRef = ref<HTMLElement | null>(null);
watch(currentIndex, async () => {
  await nextTick();
  const row = chipRowRef.value;
  const chip = row?.querySelector<HTMLElement>('[aria-current="true"]');
  if (!row || !chip || row.scrollWidth <= row.clientWidth) return;
  row.scrollTo({ left: chip.offsetLeft - row.clientWidth / 2 + chip.offsetWidth / 2, behavior: "smooth" });
});
const questionCardRef = ref<HTMLElement | null>(null);

// The control bar pins directly below the app's navbar, whose height varies
// with viewport (padding + font size) -- measure it instead of guessing.
const headerOffset = ref(0);

let submitting = false;

// handleTimeUp is a hoisted function declaration, so this reference is safe
// even though it's defined further down the file.
const { label: timerLabel, isCritical: timeIsCritical, start: startTimer, stop: stopTimer } =
  useExamTimer(handleTimeUp);

function measureHeader() {
  headerOffset.value = document.querySelector("header")?.getBoundingClientRect().height ?? 0;
}

const questions = computed<EntQuestionStudent[]>(() => exam.value?.questions ?? []);
const currentQuestion = computed<EntQuestionStudent | null>(() => questions.value[currentIndex.value] ?? null);

function isAnswered(question: EntQuestionStudent): boolean {
  return isAnsweredBy(question.qtype, answers[question.id]);
}

const answeredCount = computed(() => questions.value.filter(isAnswered).length);
const onlyWrong = ref(false);
const wrongAnswers = computed(() => (result.value?.answers ?? []).filter((a) => !a.is_correct));
const shownAnswers = computed(() => (onlyWrong.value ? wrongAnswers.value : (result.value?.answers ?? [])));
const unansweredCount = computed(() => questions.value.length - answeredCount.value);
const answeredPercent = computed(() => scorePercent(answeredCount.value, questions.value.length));

interface SubjectGroup {
  subjectName: string;
  answeredCount: number;
  // {question, globalIndex} pairs, numbered 1..N within the subject rather
  // than across the whole exam -- so "Математика 1..15" and "История 1..7"
  // both start over at 1, matching how the student picked subjects at start.
  entries: { question: EntQuestionStudent; globalIndex: number }[];
}

// Grouped by first appearance rather than assumed contiguity: the backend
// currently lays questions out subject-by-subject, but grouping this way
// stays correct even if that ordering ever changes.
const subjectGroups = computed<SubjectGroup[]>(() => {
  const bySubject = new Map<string, SubjectGroup>();
  questions.value.forEach((question, globalIndex) => {
    let group = bySubject.get(question.subject_name);
    if (!group) {
      group = { subjectName: question.subject_name, answeredCount: 0, entries: [] };
      bySubject.set(question.subject_name, group);
    }
    group.entries.push({ question, globalIndex });
    if (isAnswered(question)) group.answeredCount += 1;
  });
  return [...bySubject.values()];
});

// The palette numbers questions within their subject, so the header has to
// agree -- a palette button reading "1" under a header reading "11 / 20" is
// two different answers to "where am I". Overall progress is still on screen
// as the "Отвечено" counter.
const currentPosition = computed(() => {
  for (const group of subjectGroups.value) {
    const localIndex = group.entries.findIndex((e) => e.globalIndex === currentIndex.value);
    if (localIndex !== -1) {
      return { number: localIndex + 1, total: group.entries.length };
    }
  }
  return { number: currentIndex.value + 1, total: questions.value.length };
});

// The chip grid only ever shows one subject's questions at a time -- whichever
// subject the current question belongs to -- so it stays compact instead of
// stacking every subject's numbers on top of each other.
const activeGroup = computed<SubjectGroup | null>(
  () => subjectGroups.value.find((group) => isCurrentSubject(group)) ?? null,
);

function goTo(index: number) {
  if (index < 0 || index >= questions.value.length) return;
  currentIndex.value = index;
  // Keep the question itself in view when the palette is tall on mobile.
  questionCardRef.value?.scrollIntoView({ block: "nearest" });
}

function goNext() {
  goTo(currentIndex.value + 1);
}

function jumpToSubject(group: SubjectGroup) {
  goTo(group.entries[0].globalIndex);
}

function isCurrentSubject(group: SubjectGroup): boolean {
  return group.entries.some((e) => e.globalIndex === currentIndex.value);
}

function goPrev() {
  goTo(currentIndex.value - 1);
}

function handleKeydown(event: KeyboardEvent) {
  if (phase.value !== "exam") return;
  // Don't hijack arrows while the student is editing a short answer.
  const target = event.target as HTMLElement | null;
  if (target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return;

  if (event.key === "ArrowRight") goNext();
  else if (event.key === "ArrowLeft") goPrev();
}

const deadEnd = ref<{ to: string; label: string } | null>(null);

async function load() {
  phase.value = "loading";
  try {
    exam.value = await getEntSimulation(simulationId);
    autosave.restore(exam.value.saved_answers ?? [], exam.value.questions.map((q) => q.id));
    currentIndex.value = 0;
    phase.value = "exam";
    startTimer(exam.value.is_timed ? exam.value.remaining_seconds : null);
  } catch (e) {
    if (isAxiosError(e) && e.response?.status === 409) {
      try {
        result.value = await getEntSimulationResult(simulationId);
        autosave.clear();
        phase.value = "result";
        return;
      } catch {
        // fall through to error
      }
    }
    // Neither of these is a network blip, so "Повторить" could never help:
    // 404 -- the id is wrong or the attempt is someone else's (the server
    // answers both the same way); 403 -- the student has no approved course,
    // which gates the whole ENT section, so the way on is the catalog.
    const status = isAxiosError(e) ? e.response?.status : undefined;
    const detail = isAxiosError(e) ? e.response?.data?.detail : undefined;
    deadEnd.value =
      status === 404
        ? { to: "/ent", label: "К ЕНТ-тренажёру" }
        : status === 403
          ? { to: "/catalog", label: "К каталогу" }
          : null;
    errorMessage.value =
      status === 404
        ? "Такой симуляции нет или она не ваша."
        : status === 403
          ? typeof detail === "string" && detail
            ? detail
            : "ЕНТ-тренажёр откроется, когда учитель одобрит заявку хотя бы на один курс."
          : "Не удалось загрузить симуляцию.";
    phase.value = "error";
  }
}

onMounted(() => {
  load();
  measureHeader();
  window.addEventListener("keydown", handleKeydown);
  window.addEventListener("resize", measureHeader);
  window.addEventListener("online", onOnline);
});

onBeforeUnmount(() => {
  stopTimer();
  window.removeEventListener("keydown", handleKeydown);
  window.removeEventListener("resize", measureHeader);
  window.removeEventListener("online", onOnline);
});

// Finishing by hand with questions left blank asks first: one stray click
// on "Завершить" used to submit the whole exam with those answers as zero.
// The timer's own submit (useExamTimer above) does not ask -- time is up.
const confirmingSubmit = ref(false);

function requestSubmit() {
  if (unansweredCount.value > 0 && !confirmingSubmit.value) {
    confirmingSubmit.value = true;
    return;
  }
  confirmingSubmit.value = false;
  void handleSubmit();
}

function backToFirstUnanswered() {
  confirmingSubmit.value = false;
  const index = questions.value.findIndex((q) => !isAnswered(q));
  if (index >= 0) goTo(index);
}

/** Whether the student picked this option, for the review after submit. */
function wasChosen(answer: EntSimulationResultAnswer, choiceId: number): boolean {
  const given = answer.given_answer;
  return given?.choice_id === choiceId || (given?.choice_ids ?? []).includes(choiceId);
}

async function handleSubmit() {
  if (submitting || !exam.value) return;
  stopTimer();
  if (!(await sendAnswers())) {
    errorMessage.value = "Не удалось отправить ответы. Попробуйте ещё раз.";
    phase.value = "error";
  }
}

/** One submit; true once the result is on screen. */
async function sendAnswers(): Promise<boolean> {
  if (submitting) return false;
  submitting = true;
  try {
    result.value = await submitEntSimulation(simulationId, Object.values(answers));
    autosave.clear();
    phase.value = "result";
    window.scrollTo({ top: 0 });
    return true;
  } catch (e) {
    // 409: already closed -- by the server at the cutoff (graded on the
    // autosaved answers) or from another tab. The result exists; show it.
    if (isAxiosError(e) && e.response?.status === 409) {
      try {
        result.value = await getEntSimulationResult(simulationId);
        autosave.clear();
        phase.value = "result";
        window.scrollTo({ top: 0 });
        return true;
      } catch {
        return false;
      }
    }
    return false;
  } finally {
    submitting = false;
  }
}

// ── Hard cutoff ─────────────────────────────────────────────────────────
// At 00:00 the answers lock and go to the server by themselves. The server
// accepts them only for a short grace after the deadline (SUBMIT_GRACE), so
// a failed send is retried at once rather than left for the student to
// notice -- and if every retry fails, the screen says so plainly.
const timeUp = ref(false);
const timeUpSendFailed = ref(false);
const TIME_UP_RETRY_DELAYS_MS = [0, 2000, 5000];

async function handleTimeUp() {
  timeUp.value = true;
  confirmingSubmit.value = false;
  timeUpSendFailed.value = false;
  for (const delay of TIME_UP_RETRY_DELAYS_MS) {
    if (delay) await new Promise((resolve) => setTimeout(resolve, delay));
    if (phase.value === "result") return;
    if (await sendAnswers()) return;
  }
  timeUpSendFailed.value = true;
}

// No network at 00:00: the send resumes by itself once it is back, rather
// than waiting for the student to find "Отправить снова".
function onOnline() {
  if (timeUp.value && timeUpSendFailed.value && phase.value === "exam") void handleTimeUp();
}

const resultPercent = computed(() =>
  result.value ? scorePercent(result.value.total_score, result.value.max_score) : 0,
);

const RING_CIRCUMFERENCE = 2 * Math.PI * 52;
const ringDashOffset = computed(() => RING_CIRCUMFERENCE * (1 - resultPercent.value / 100));

const TONE_TEXT: Record<string, string> = {
  success: "text-green-700 dark:text-green-500",
  warning: "text-amber-700 dark:text-amber-500",
  danger: "text-red-600 dark:text-red-400",
};
const TONE_STROKE: Record<string, string> = {
  success: "stroke-green-600 dark:stroke-green-500",
  warning: "stroke-amber-600 dark:stroke-amber-500",
  danger: "stroke-red-500 dark:stroke-red-400",
};
const TONE_BAR: Record<string, string> = {
  success: "bg-green-600 dark:bg-green-500",
  warning: "bg-amber-600 dark:bg-amber-500",
  danger: "bg-red-500 dark:bg-red-400",
};

/** Per-subject totals for the result screen -- the single overall number
 * hides which subject actually cost the points. */
const resultBySubject = computed(() => {
  const bySubject = new Map<string, { name: string; score: number; max: number }>();
  for (const answer of result.value?.answers ?? []) {
    const row = bySubject.get(answer.subject_name) ?? { name: answer.subject_name, score: 0, max: 0 };
    row.score += answer.score_awarded;
    row.max += answer.max_score;
    bySubject.set(answer.subject_name, row);
  }
  return [...bySubject.values()].map((row) => {
    const percent = scorePercent(row.score, row.max);
    return { ...row, percent, tone: scoreTone(percent) };
  });
});

function timingLabel(r: EntSimulationResult): string {
  if (!r.is_timed) return "Без ограничения по времени";
  return r.time_expired ? "С таймером — время вышло" : "С таймером — уложился в срок";
}
</script>

<template>
  <PageContainer>
    <div v-if="phase === 'loading'" class="mx-auto max-w-[42rem] space-y-4">
      <div class="h-24 w-full animate-pulse rounded-2xl bg-paper-2"></div>
      <div class="h-72 w-full animate-pulse rounded-2xl bg-paper-2"></div>
    </div>

    <div v-else-if="phase === 'error'" class="flex min-h-[60vh] flex-col items-center justify-center gap-3 text-center">
      <p class="max-w-md" :class="deadEnd ? 'text-ink-2' : 'text-clay'">{{ errorMessage }}</p>
      <router-link v-if="deadEnd" :to="deadEnd.to" class="btn-primary">{{ deadEnd.label }}</router-link>
      <BaseButton v-else variant="secondary" @click="load">Повторить</BaseButton>
    </div>

    <template v-else-if="phase === 'exam' && exam && currentQuestion">
      <!-- ── Sticky control bar: timer + question palette ──────────── -->
      <div
        class="sticky z-10 mb-5 rounded-2xl border border-line bg-paper/95 px-4 py-3 shadow-sm backdrop-blur"
        :style="{ top: `${headerOffset}px` }"
      >
        <div class="flex items-center justify-between gap-3">
          <div class="min-w-0">
            <p class="text-sm font-semibold text-ink">
              Вопрос {{ currentPosition.number }} <span class="text-ink-3">/ {{ currentPosition.total }}</span>
            </p>
            <p class="truncate text-xs text-ink-3">{{ capitalize(currentQuestion.subject_name) }}</p>
            <p
              v-if="AUTOSAVE_LABEL[autosave.state.value]"
              class="mt-0.5 truncate text-[11px]"
              :class="autosave.state.value === 'offline' || autosave.state.value === 'error' ? 'text-amber-700 dark:text-amber-400' : 'text-ink-3'"
              role="status"
              aria-live="polite"
            >
              {{ AUTOSAVE_LABEL[autosave.state.value] }}
            </p>
          </div>

          <div class="flex shrink-0 items-center gap-2.5">
            <div class="hidden text-right sm:block">
              <p class="text-[10px] uppercase tracking-wide text-ink-3">Отвечено</p>
              <p class="text-sm font-semibold tabular-nums text-ink">{{ answeredCount }} / {{ questions.length }}</p>
            </div>
            <div
              v-if="timerLabel"
              class="flex items-center gap-2 rounded-xl px-3 py-2 tabular-nums transition-colors duration-300"
              :class="
                timeIsCritical
                  ? 'bg-red-500/15 text-red-600 dark:text-red-400'
                  : 'bg-paper-2 text-ink'
              "
            >
              <svg class="h-4 w-4 shrink-0 opacity-70" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8">
                <circle cx="10" cy="11" r="7" />
                <path d="M10 8v3.5l2 1.5M7.5 2h5" stroke-linecap="round" />
              </svg>
              <span class="text-lg font-bold leading-none" :class="timeIsCritical ? 'animate-pulse' : ''">
                {{ timerLabel }}
              </span>
            </div>
            <BaseBadge v-else tone="neutral">Без таймера</BaseBadge>
          </div>
        </div>

        <!-- Overall progress: the palette below only covers the active
             subject, so this is the one place the whole exam is visible. -->
        <div class="mt-2.5 h-1.5 overflow-hidden rounded-full bg-paper-2">
          <div
            class="h-full rounded-full bg-moss transition-[width] duration-300 ease-out"
            :style="{ width: `${answeredPercent}%` }"
          />
        </div>

        <!-- Subject tabs: one horizontal row, active tab in solid moss.
             Skipped for single-subject exams, where it'd just repeat the
             header's subject name. -->
        <div
          v-if="subjectGroups.length > 1"
          class="-mx-4 mt-3 flex gap-2 overflow-x-auto px-4 py-0.5 [scrollbar-width:none] sm:mx-0 sm:flex-wrap sm:overflow-visible sm:px-0 sm:py-0"
        >
          <button
            v-for="group in subjectGroups"
            :key="group.subjectName"
            type="button"
            class="shrink-0 whitespace-nowrap rounded-xl px-3 py-2 text-xs font-medium transition-colors duration-150"
            :class="
              isCurrentSubject(group)
                ? 'bg-moss text-moss-fg'
                : 'bg-paper-2 text-ink-2 hover:bg-line hover:text-ink'
            "
            @click="jumpToSubject(group)"
          >
            {{ capitalize(group.subjectName) }}
            <span :class="isCurrentSubject(group) ? 'text-moss-fg/80' : 'text-ink-3'">
              {{ group.answeredCount }}/{{ group.entries.length }}
            </span>
          </button>
        </div>

        <!-- Question chips: only the active subject's questions. On a phone
             they are a single row that scrolls sideways (and follows the
             current question), so the sticky bar stays short and the question
             itself gets the screen; from sm up they wrap into a grid. -->
        <div
          v-if="activeGroup"
          ref="chipRowRef"
          class="-mx-4 mt-2 flex gap-1.5 overflow-x-auto px-4 py-1 [scrollbar-width:none] sm:mx-0 sm:mt-3 sm:flex-wrap sm:overflow-visible sm:px-0 sm:py-0"
        >
          <button
            v-for="(entry, localIndex) in activeGroup.entries"
            :key="entry.question.id"
            type="button"
            class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-xs transition-colors duration-150"
            :class="
              entry.globalIndex === currentIndex
                ? 'bg-paper font-bold text-ink ring-2 ring-moss'
                : isAnswered(entry.question)
                  ? 'bg-moss font-semibold text-moss-fg'
                  : 'bg-paper-2 text-ink-3'
            "
            :aria-label="`${activeGroup.subjectName}, вопрос ${localIndex + 1}${isAnswered(entry.question) ? ', отвечен' : ''}`"
            :aria-current="entry.globalIndex === currentIndex ? 'true' : undefined"
            @click="goTo(entry.globalIndex)"
          >
            {{ localIndex + 1 }}
          </button>
        </div>
      </div>

      <div class="mx-auto max-w-[42rem] space-y-4">
        <!-- ── Current question ──────────────────────────────────────── -->
        <section ref="questionCardRef" class="card space-y-4 p-5">
          <div class="flex flex-wrap items-center gap-2 text-xs text-ink-3">
            <BaseBadge tone="neutral">{{ capitalize(currentQuestion.subject_name) }}</BaseBadge>
            <span>{{ currentQuestion.max_score }} {{ pluralRu(currentQuestion.max_score, ["балл", "балла", "баллов"]) }}</span>
          </div>

          <!-- Questions 26-30 of a profile subject: the passage comes first. -->
          <div
            v-if="currentQuestion.context_text"
            class="max-h-80 overflow-y-auto whitespace-pre-line rounded-xl border border-line bg-paper-2/60 px-4 py-3 text-sm leading-relaxed text-ink"
          >
            <p class="mb-1 text-xs font-medium uppercase tracking-wide text-ink-3">Прочитайте текст</p>
            {{ currentQuestion.context_text }}
          </div>

          <p class="text-body-lg font-medium text-ink"><SmartText :text="currentQuestion.text" /></p>

          <img
            v-if="currentQuestion.has_image"
            :src="getEntQuestionImageUrl(currentQuestion.id)"
            alt="Изображение к вопросу"
            class="max-h-96 w-full rounded-xl border border-line object-contain"
          />

          <QuestionRenderer
            :model-value="answers[currentQuestion.id]"
            :question="currentQuestion"
            :disabled="timeUp"
            @update:model-value="(answer) => setAnswer(currentQuestion!.id, answer)"
          />
        </section>

        <!-- ── Navigation ────────────────────────────────────────────── -->
        <div class="flex items-center justify-between gap-3">
          <BaseButton variant="secondary" :disabled="currentIndex === 0" @click="goPrev">← Назад</BaseButton>
          <!-- Keyboard hint only where there is a keyboard to use it. -->
          <span class="hidden text-xs text-ink-3 sm:inline">← → для перехода</span>
          <BaseButton
            variant="secondary"
            :disabled="currentIndex === questions.length - 1"
            @click="goNext"
          >
            Вперёд →
          </BaseButton>
        </div>

        <div
          v-if="timeUp"
          class="card border-amber-500/50 bg-amber-500/10 p-5 text-sm"
          role="alert"
        >
          <p class="font-semibold text-ink">Время вышло</p>
          <template v-if="!timeUpSendFailed">
            <p class="mt-1 text-ink-2">Ответы больше не принимаются — отправляем то, что вы успели отметить…</p>
          </template>
          <template v-else>
            <p class="mt-1 text-red-700 dark:text-red-400">
              Не удалось отправить ответы. Проверьте интернет и отправьте снова — после окончания времени сервер
              ждёт их совсем недолго.
            </p>
            <BaseButton variant="cta" class="mt-3" :disabled="submitting" @click="handleTimeUp">Отправить снова</BaseButton>
          </template>
        </div>

        <div v-else class="card p-5">
          <p v-if="unansweredCount > 0" class="mb-3 text-sm text-ink-2">
            Без ответа осталось: <span class="font-medium text-ink">{{ unansweredCount }}</span>. Непройденные вопросы
            отмечены в списке сверху.
          </p>
          <p v-else class="mb-3 text-sm text-moss">Все вопросы отвечены.</p>

          <p v-if="errorMessage" class="mb-3 text-sm text-clay">{{ errorMessage }}</p>
          <div
            v-if="confirmingSubmit && unansweredCount > 0"
            class="mb-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-sm text-ink"
            role="alert"
          >
            <p class="font-medium">
              Сдать с {{ unansweredCount }}
              {{ pluralRu(unansweredCount, ["вопросом", "вопросами", "вопросами"]) }} без ответа?
            </p>
            <p class="mt-0.5 text-ink-2">За них будет 0 баллов, вернуться к экзамену после сдачи нельзя.</p>
            <div class="mt-3 flex flex-wrap gap-2">
              <BaseButton variant="secondary" @click="backToFirstUnanswered">К первому без ответа</BaseButton>
              <BaseButton variant="danger" :disabled="submitting" @click="requestSubmit">Всё равно сдать</BaseButton>
            </div>
          </div>
          <BaseButton
            v-else
            variant="cta"
            class="w-full sm:w-auto"
            :disabled="submitting"
            @click="requestSubmit"
          >
            Завершить и сдать
          </BaseButton>
        </div>
      </div>
    </template>

    <div v-else-if="phase === 'exam'" class="card mx-auto flex max-w-[42rem] flex-col items-center gap-3 px-6 py-12 text-center">
      <span class="flex h-14 w-14 items-center justify-center rounded-full bg-paper-2 text-ink-3">
        <svg class="h-7 w-7" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6">
          <path d="M4 7h6l2 2h8v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7Z" stroke-linejoin="round" />
        </svg>
      </span>
      <p class="font-medium text-ink">В этой попытке не осталось вопросов</p>
      <p class="max-w-xs text-sm text-ink-2">
        Похоже, вопросы для этой симуляции были удалены после её начала. Начните новую попытку в ЕНТ-тренажёре.
      </p>
      <router-link to="/ent" class="btn-primary">К ЕНТ-тренажёру</router-link>
    </div>

    <template v-else-if="phase === 'result' && result">
      <div class="mx-auto max-w-[42rem] space-y-6">
        <section class="card overflow-hidden">
          <div class="flex flex-col items-center gap-5 p-6 text-center sm:flex-row sm:text-left">
            <div class="relative h-32 w-32 shrink-0">
              <svg class="h-full w-full -rotate-90" viewBox="0 0 120 120">
                <circle cx="60" cy="60" r="52" fill="none" stroke-width="10" class="stroke-paper-2" />
                <circle
                  cx="60"
                  cy="60"
                  r="52"
                  fill="none"
                  stroke-width="10"
                  stroke-linecap="round"
                  :class="TONE_STROKE[scoreTone(resultPercent)]"
                  :stroke-dasharray="RING_CIRCUMFERENCE"
                  :stroke-dashoffset="ringDashOffset"
                  style="transition: stroke-dashoffset 900ms cubic-bezier(0.16, 1, 0.3, 1)"
                />
              </svg>
              <div class="absolute inset-0 flex flex-col items-center justify-center">
                <span class="text-3xl font-bold tabular-nums" :class="TONE_TEXT[scoreTone(resultPercent)]">
                  {{ resultPercent }}%
                </span>
                <span class="text-xs text-ink-3">{{ result.total_score }} / {{ result.max_score }}</span>
              </div>
            </div>

            <div class="min-w-0 flex-1">
              <h1 class="font-display text-display-sm text-ink">Результат</h1>
              <div class="mt-2 flex flex-wrap items-center justify-center gap-2 sm:justify-start">
                <span class="rounded-full bg-moss px-3 py-1 text-sm font-semibold text-moss-fg">
                  +{{ result.xp_earned }} XP
                </span>
                <BaseBadge :tone="result.time_expired ? 'danger' : 'neutral'">{{ timingLabel(result) }}</BaseBadge>
              </div>
              <div class="mt-4 flex flex-wrap justify-center gap-2 sm:justify-start">
                <router-link to="/ent" class="btn-primary px-4 py-2 text-sm">Пройти ещё раз</router-link>
                <router-link to="/leaderboard" class="btn-ghost px-4 py-2 text-sm">Рейтинг</router-link>
              </div>
            </div>
          </div>

          <div v-if="resultBySubject.length > 1" class="border-t border-line px-6 py-4">
            <p class="mb-3 text-xs uppercase tracking-wide text-ink-3">По предметам</p>
            <div class="space-y-2.5">
              <div v-for="row in resultBySubject" :key="row.name" class="flex items-center gap-3 text-sm">
                <span class="w-32 shrink-0 leading-snug text-ink-2 sm:w-44">{{ capitalize(row.name) }}</span>
                <div class="h-2 flex-1 overflow-hidden rounded-full bg-paper-2">
                  <div
                    class="h-full rounded-full transition-[width] duration-700 ease-out"
                    :class="TONE_BAR[row.tone]"
                    :style="{ width: `${row.percent}%` }"
                  />
                </div>
                <span class="w-14 shrink-0 text-right tabular-nums text-ink">{{ row.score }}/{{ row.max }}</span>
              </div>
            </div>
          </div>
        </section>

        <div class="flex flex-wrap items-center justify-between gap-2">
          <p class="text-sm font-medium text-ink">Разбор ответов</p>
          <!-- A full ЕНТ is 120 questions: on a phone that is a very long
               scroll to find the few that went wrong. -->
          <div v-if="wrongAnswers.length && wrongAnswers.length < result.answers.length" class="inline-flex rounded-xl border border-line bg-paper-2 p-1 text-sm">
            <button
              v-for="opt in ([
                { key: false, label: `Все (${result.answers.length})` },
                { key: true, label: `Ошибки (${wrongAnswers.length})` },
              ] as const)"
              :key="String(opt.key)"
              type="button"
              class="min-h-9 rounded-lg px-3 font-medium"
              :class="onlyWrong === opt.key ? 'bg-paper text-ink shadow-sm' : 'text-ink-2'"
              :aria-pressed="onlyWrong === opt.key"
              @click="onlyWrong = opt.key"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>

        <section
          v-for="answer in shownAnswers"
          :key="answer.question_id"
          class="card space-y-2 border-l-[3px] p-4"
          :class="
            answer.is_correct
              ? 'border-l-green-600 dark:border-l-green-500'
              : answer.score_awarded > 0
                ? 'border-l-amber-600 dark:border-l-amber-500'
                : 'border-l-red-500 dark:border-l-red-400'
          "
        >
          <div class="flex items-center gap-2 text-xs text-ink-3">
            <BaseBadge tone="neutral">{{ capitalize(answer.subject_name) }}</BaseBadge>
            <BaseBadge :tone="answer.is_correct ? 'success' : answer.score_awarded > 0 ? 'warning' : 'danger'">
              {{ answer.score_awarded }} / {{ answer.max_score }}
            </BaseBadge>
          </div>
          <details v-if="answer.context_text" class="rounded-xl border border-line bg-paper-2/60 px-4 py-2 text-sm text-ink-2">
            <summary class="cursor-pointer text-xs font-medium text-ink-3">Текст задания</summary>
            <p class="mt-2 whitespace-pre-line">{{ answer.context_text }}</p>
          </details>
          <p class="text-body-lg font-medium text-ink"><SmartText :text="answer.text" /></p>

          <img
            v-if="answer.has_image"
            loading="lazy"
            decoding="async"
            :src="getEntQuestionImageUrl(answer.question_id)"
            alt="Изображение к вопросу"
            class="max-h-72 w-full rounded-xl border border-line object-contain"
          />

          <ul v-if="answer.choices.length" class="space-y-1.5 text-sm">
            <li
              v-for="(choice, i) in answer.choices"
              :key="choice.id"
              class="flex items-center gap-2.5 rounded-lg px-2 py-1.5"
              :class="
                choice.is_correct ? 'bg-green-600/10' : wasChosen(answer, choice.id) ? 'bg-red-500/10' : ''
              "
            >
              <span
                class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-xs font-semibold"
                :class="
                  choice.is_correct
                    ? 'bg-green-600 text-white dark:bg-green-500 dark:text-zinc-900'
                    : wasChosen(answer, choice.id)
                      ? 'bg-red-500 text-white dark:bg-red-400 dark:text-zinc-900'
                      : 'bg-paper-2 text-ink-3'
                "
              >
                {{ optionLetter(i) }}
              </span>
              <span class="flex-1" :class="choice.is_correct ? 'font-medium text-ink' : 'text-ink-2'"><SmartText :text="choice.text" /></span>
              <!-- The review used to mark only the right answer, so a wrong
                   pick was indistinguishable from an untouched option. -->
              <span
                v-if="wasChosen(answer, choice.id)"
                class="shrink-0 text-[11px] font-medium"
                :class="choice.is_correct ? 'text-green-700 dark:text-green-400' : 'text-red-600 dark:text-red-400'"
              >
                ваш ответ
              </span>
            </li>
          </ul>

          <ul v-else-if="answer.match_pairs.length" class="space-y-1 text-sm">
            <template v-for="pair in answer.match_pairs" :key="pair.id">
              <li v-if="pair.prompt_text !== null" class="text-ink-2">
                <SmartText :text="pair.prompt_text" /> → <SmartText :text="pair.answer_text" />
              </li>
              <li v-else class="text-ink-3">Лишний вариант: <SmartText :text="pair.answer_text" /></li>
            </template>
          </ul>

          <ul v-else-if="answer.answer_variants.length" class="space-y-1 text-sm text-ink-2">
            <li v-if="answer.given_answer?.text" :class="answer.is_correct ? '' : 'text-red-600 dark:text-red-400'">
              Ваш ответ: <span class="font-medium">{{ answer.given_answer.text }}</span>
            </li>
            <li>Верный ответ: {{ answer.answer_variants.map((v) => v.text).join(", ") }}</li>
          </ul>

          <p v-if="answer.answer_revealed === false" class="rounded-lg bg-paper-2 px-3 py-2 text-sm text-ink-2">
            Вы не ответили на этот вопрос, поэтому правильный ответ не показывается. Попробуйте ответить в следующий раз.
          </p>
        </section>
      </div>
    </template>
  </PageContainer>
</template>
