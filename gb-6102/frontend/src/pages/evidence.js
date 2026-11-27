import { api } from "../api/workbench.js";
import { errorText, field } from "../components/common/fields.js";
import { empty, pageHeading, section } from "../components/common/panel.js";
import { resultTable } from "../components/common/table.js";
import { DeliveryStates } from "../constants/states.js";
import { poll } from "../hooks/poll.js";
import { submit } from "../hooks/submit.js";
import { el } from "../utils/dom.js";
import { cell, download, time } from "../utils/format.js";

function reviewForm(id, saved) {
  const form = el("form", {id: "review-form"},
    field("复核意见", el("textarea", {name: "note", required: true, minlength: 3, maxlength: 500, rows: 3})),
    errorText(), el("button", {type: "submit"}, "签署复核"));
  submit(form, async values => saved(await api.submitReview(id, {note: values.get("note")})));
  return form;
}

function signature(review) {
  return el("div", {"data-testid": "reviewed", class: "signature"},
    el("strong", {}, `已签署 · ${review.actor}`), el("p", {}, review.note), el("time", {}, time(review.created_at)));
}

function handoffView(delivery) {
  if (!delivery) return empty("签署复核后自动交接印务台。");
  if (delivery.status === "sent") return el("div", {"data-testid": "handed-over", class: "signature"},
    el("strong", {}, `${DeliveryStates.sent} · 印务回执 ${delivery.receipt}`),
    el("p", {}, `印务台已登记核收单${delivery.attempts > 1 ? `，第 ${delivery.attempts} 次推送送达` : "，一次送达"}。`),
    el("time", {}, time(delivery.sent_at)));
  return el("div", {"data-testid": "handoff-pending", class: "signature"},
    el("strong", {}, `${DeliveryStates.pending} · 等待印务台回执`),
    el("p", {}, delivery.last_error ? `印务台暂不可达（${delivery.last_error}），自动补送中。` : "交接任务已登记，推送中。"));
}

export async function evidencePage(config, user, route, signal) {
  const runs = (await api.runs()).filter(item => item.status === "done");
  const run = route.id ? await api.run(route.id) : runs[0];
  if (!run?.result) return el("div", {class: "page"},
    pageHeading(config.modules[3], null), empty("成功执行一个批次后可以查看、签核和下载证据。"),
    el("a", {href: "#runs"}, config.modules[2]));

  const review = await api.review(run.id);
  const issue = errorText();
  const button = el("button", {type: "button", onclick: async () => {
    button.disabled = true;
    issue.textContent = "";
    try {
      await download(await api.export(run.id), `evidence-${run.id}.json`);
    } catch (error) {
      issue.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  }}, "导出证据");
  const handoff = el("div", {});
  async function refreshHandoff() {
    try {
      const next = await api.delivery(run.id, signal);
      if (signal?.aborted) return false;
      handoff.replaceChildren(handoffView(next));
      return next?.status !== "sent";
    } catch {
      return false;
    }
  }
  const signing = el("div", {});
  signing.append(review ? signature(review) : user.role === "reviewer" ?
    reviewForm(run.id, data => {
      signing.replaceChildren(signature(data));
      poll(refreshHandoff, signal);
    }) : empty("待复核员签署。"));
  if (review) {
    const delivery = await api.delivery(run.id, signal);
    handoff.append(handoffView(delivery));
    if (delivery?.status !== "sent") poll(refreshHandoff, signal);
  } else {
    handoff.append(handoffView(null));
  }
  const options = el("select", {"aria-label": "选择已完成的批次", onchange: event => {
    location.hash = `evidence/${event.target.value}`;
  }}, runs.map(item => el("option", {value: item.id, selected: item.id === run.id}, `#${item.id} ${item.case_title}`)));
  return el("div", {class: "page evidence"},
    pageHeading(config.modules[3], run.case_title, button),
    issue, options,
    el("section", {class: "feature evidence-summary"}, el("div", {}, el("h2", {}, "批次判定"), el("p", {}, run.result.summary)),
      el("details", {}, el("summary", {}, "证据摘要"), el("code", {}, run.digest))),
    el("dl", {class: "metrics"}, Object.entries(run.result.metrics).map(([label, value]) =>
      el("div", {}, el("dt", {}, label), el("dd", {}, cell(value))))),
    section("业务结果明细", run.result.rows.length ? resultTable(run.result.rows) : empty("此批次无明细。")),
    section("复核签署", signing),
    section("印务交接", handoff));
}
