const photoFiles = [
  "WhatsApp Image 2026-10-30 at 16.38.10 (1).jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.10.jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.11 (1).jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.11 (2).jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.11.jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.12 (1).jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.12 (2).jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.12 (3).jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.12.jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.13 (1).jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.13 (2).jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.13.jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.14 (1).jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.14 (2).jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.14.jpeg",
  "WhatsApp Image 2026-10-30 at 16.38.15.jpeg"
];
const slides = photoFiles.map((filename, index) => ({
  src: `./media/${encodeURIComponent(filename)}`,
  alt: `JB Student Village residence photo ${index + 1}`,
  caption: `Residence life · ${String(index + 1).padStart(2, "0")}`
}));
let activeSlide = 0;
let authMode = "login";
let currentUser = null;

const authDialog = document.querySelector("#auth-dialog");
const applicationDialog = document.querySelector("#application-dialog");

async function api(url, options = {}) {
  const response = await fetch(url, {
    credentials: "same-origin",
    ...options,
    headers: {
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...options.headers
    }
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || "The request could not be completed.");
  return result;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, character => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[character]));
}

function setAuthMode(mode) {
  authMode = mode;
  const signup = mode === "signup";
  document.querySelector("#tab-login").classList.toggle("active", !signup);
  document.querySelector("#tab-signup").classList.toggle("active", signup);
  document.querySelector("#tab-login").setAttribute("aria-selected", String(!signup));
  document.querySelector("#tab-signup").setAttribute("aria-selected", String(signup));
  document.querySelector("#name-field").hidden = !signup;
  document.querySelector("#auth-name").required = signup;
  document.querySelector("#role-choice").hidden = !signup;
  document.querySelector("#auth-title").textContent = signup ? "Create your account" : "Welcome back";
  document.querySelector("#auth-submit").textContent = signup ? "Create account" : "Log in";
  document.querySelector("#auth-password").autocomplete = signup ? "new-password" : "current-password";
  document.querySelector("#auth-note").textContent = signup
    ? "Manager sign-up is limited to email addresses authorized by the residence administrator."
    : "Applicants and residence managers use the same secure login. Your account role is assigned by the server.";
  document.querySelector("#auth-message").textContent = "";
}

function openAuth(mode) {
  setAuthMode(mode);
  authDialog.showModal();
}

function showPortal(id) {
  document.querySelector("#applicant-portal").classList.toggle("active", id === "applicant-portal");
  document.querySelector("#manager-portal").classList.toggle("active", id === "manager-portal");
  document.querySelector(`#${id}`).scrollIntoView({ behavior: "smooth", block: "start" });
}

async function renderPortal() {
  document.querySelector("#applicant-portal").classList.remove("active");
  document.querySelector("#manager-portal").classList.remove("active");
  if (!currentUser) return;

  const manager = currentUser.role === "manager";
  const portalId = manager ? "manager-portal" : "applicant-portal";
  showPortalWithoutScroll(portalId);
  try {
    const result = await api("/api/applications");
    if (manager) {
      document.querySelector("#manager-email").textContent = currentUser.email;
      renderManagerApplications(result.applications);
      await loadManagerIntakeSettings();
    } else {
      document.querySelector("#account-email").textContent = currentUser.email;
      document.querySelector("#applicant-welcome").textContent = `Signed in as ${currentUser.name}. Follow your 2027 residence application here.`;
      renderApplicantApplications(result.applications);
    }
  } catch (error) {
    document.querySelector(manager ? "#manager-applications" : "#applicant-applications").innerHTML = `<div class="empty-state">${escapeHtml(error.message)}</div>`;
  }
}

function renderIntakeOptions(intakes) {
  const applicationSelect = document.querySelector("#app-intake-year");
  const selectedYear = applicationSelect.value || "2027";
  applicationSelect.innerHTML = intakes.map(intake => `<option value="${intake.year}">${intake.year}${intake.year === 2027 ? " (current intake)" : ""}</option>`).join("");
  applicationSelect.value = intakes.some(intake => String(intake.year) === selectedYear) ? selectedYear : "2027";
  const managerSelect = document.querySelector("#manager-intake-year");
  if (managerSelect && !managerSelect.options.length) {
    managerSelect.innerHTML = intakes.map(intake => `<option value="${intake.year}">${intake.year}</option>`).join("");
  }
  return intakes;
}

async function getIntakes() {
  const result = await api("/api/intakes");
  return renderIntakeOptions(result.intakes);
}

function intakeMessage(intake) {
  if (intake.notice) return intake.notice;
  if (intake.capacityReached) return `Applications for ${intake.year} have reached residence capacity. Please contact the residence manager for guidance.`;
  if (!intake.applicationsOpen) return `Applications for ${intake.year} are closed. Please contact the residence manager for guidance.`;
  return "";
}

function updatePublicIntake(intakes) {
  const intake = intakes.find(item => item.year === 2027);
  if (!intake) return;
  const headline = document.querySelector("#public-intake-headline");
  const status = document.querySelector("#public-intake-status");
  if (intake.capacityReached) {
    headline.textContent = "2027 applications have reached residence capacity.";
    status.textContent = "Capacity reached";
  } else if (!intake.applicationsOpen) {
    headline.textContent = "2027 residence applications are closed.";
    status.textContent = "Applications closed";
  } else {
    headline.textContent = "2027 residence applications are open.";
    status.textContent = "Applications open";
  }
}

async function updateApplicationAvailability() {
  const selectedYear = Number(document.querySelector("#app-intake-year").value || 2027);
  const message = document.querySelector("#application-intake-notice");
  const submit = document.querySelector("#application-form [type=submit]");
  try {
    const intakes = await getIntakes();
    updatePublicIntake(intakes);
    const intake = intakes.find(item => item.year === selectedYear);
    message.textContent = intake ? intakeMessage(intake) : "This application year is not available.";
    submit.disabled = !intake || !intake.isOpen;
  } catch (error) {
    message.textContent = error.message;
    submit.disabled = true;
  }
}

async function loadManagerIntakeSettings() {
  const intakes = await getIntakes();
  updatePublicIntake(intakes);
  const selectedYear = Number(document.querySelector("#manager-intake-year").value || 2027);
  const intake = intakes.find(item => item.year === selectedYear);
  if (!intake) return;
  document.querySelector("#manager-intake-open").value = intake.applicationsOpen ? "open" : "closed";
  document.querySelector("#manager-intake-capacity").value = intake.capacity;
  document.querySelector("#manager-intake-notice").value = intake.notice;
  document.querySelector("#manager-intake-summary").textContent = `${intake.applicationsCount} of ${intake.capacity} places used${intake.capacityReached ? " · capacity reached" : ""}${intake.applicationsOpen ? " · applications open" : " · applications closed"}.`;
}

function showPortalWithoutScroll(id) {
  document.querySelector("#applicant-portal").classList.toggle("active", id === "applicant-portal");
  document.querySelector("#manager-portal").classList.toggle("active", id === "manager-portal");
}

function renderApplicantApplications(applications) {
  const target = document.querySelector("#applicant-applications");
  if (!applications.length) {
    target.innerHTML = `<div class="empty-state">You haven't submitted an application yet. <button class="button small" type="button" id="start-application">Start application</button></div>`;
    document.querySelector("#start-application").addEventListener("click", () => {
      document.querySelector("#app-name").value = currentUser.name;
      applicationDialog.showModal();
    });
    return;
  }
  target.innerHTML = applications.map(application => `<article class="status-card"><div><h3>${escapeHtml(application.name)} <span style="color:var(--muted);font-weight:500">· ${escapeHtml(application.reference)}</span></h3><p>${escapeHtml(application.course)} · ${escapeHtml(application.studyYear)} · Intake ${escapeHtml(application.intakeYear)} · Submitted ${new Date(application.submittedAt).toLocaleDateString()}</p>${application.feedback ? `<p style="margin-top:11px;color:var(--ink)"><strong>Manager update:</strong> ${escapeHtml(application.feedback)}</p>` : `<p style="margin-top:9px">No manager feedback yet.</p>`}</div><span class="status-pill" data-status="${escapeHtml(application.status)}">${escapeHtml(application.status)}</span></article>`).join("");
}

function renderManagerApplications(applications) {
  const target = document.querySelector("#manager-applications");
  if (!applications.length) {
    target.innerHTML = '<div class="empty-state">No applications have been submitted yet.</div>';
    return;
  }
  target.innerHTML = applications.map(application => `<article class="manager-row" data-reference="${escapeHtml(application.reference)}"><div><strong>${escapeHtml(application.name)}</strong><small>${escapeHtml(application.reference)} · ${escapeHtml(application.studentNumber)}</small><small>Intake ${escapeHtml(application.intakeYear)} · ${escapeHtml(application.email)} · ${escapeHtml(application.phone)}</small></div><div><strong>${escapeHtml(application.course)}</strong><small>${escapeHtml(application.studyYear)} · NSFAS: ${escapeHtml(application.nsfas)}</small><small>Received ${new Date(application.submittedAt).toLocaleDateString()}</small></div><div class="manager-feedback"><label class="field"><span class="sr-only">Feedback for ${escapeHtml(application.name)}</span><textarea data-feedback maxlength="2000" placeholder="Write applicant feedback">${escapeHtml(application.feedback)}</textarea></label></div><div><label class="field"><span class="sr-only">Application status</span><select data-status><option value="Submitted" ${application.status === "Submitted" ? "selected" : ""}>Submitted</option><option value="Under review" ${application.status === "Under review" ? "selected" : ""}>Under review</option><option value="Waiting list" ${["Waiting list", "Waitlisted"].includes(application.status) ? "selected" : ""}>Waiting list</option><option value="Application approved" ${["Application approved", "Approved"].includes(application.status) ? "selected" : ""}>Application approved</option><option value="Declined" ${application.status === "Declined" ? "selected" : ""}>Declined</option></select></label><div class="manager-actions"><button class="button small manager-save" type="button">Save update</button><button class="button small danger manager-delete" type="button" aria-label="Delete application ${escapeHtml(application.reference)}">Delete</button></div><p class="form-message" data-save-message role="status"></p></div></article>`).join("");
  target.querySelectorAll(".manager-row").forEach(row => row.querySelector(".manager-save").addEventListener("click", async event => {
    const button = event.currentTarget;
    const message = row.querySelector("[data-save-message]");
    button.disabled = true;
    message.textContent = "";
    try {
      const result = await api(`/api/applications/${encodeURIComponent(row.dataset.reference)}`, {
        method: "PATCH",
        body: JSON.stringify({ status: row.querySelector("[data-status]").value, feedback: row.querySelector("[data-feedback]").value.trim() })
      });
      button.textContent = "Saved";
      message.textContent = result.emailStatus === "sent"
        ? "Saved. Email notification sent to the applicant."
        : result.emailStatus === "failed"
          ? "Saved. Email could not be sent; the applicant can still see this update in their portal."
          : "Saved. Email is not configured; the applicant can see this update in their portal.";
      window.setTimeout(() => { if (button.isConnected) button.textContent = "Save update"; }, 1400);
    } catch (error) {
      message.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  }));
  target.querySelectorAll(".manager-delete").forEach(button => button.addEventListener("click", async event => {
    const deleteButton = event.currentTarget;
    const row = deleteButton.closest(".manager-row");
    const reference = row.dataset.reference;
    if (!window.confirm(`Permanently delete application ${reference}? The applicant will no longer see it in their portal.`)) return;
    deleteButton.disabled = true;
    try {
      await api(`/api/applications/${encodeURIComponent(reference)}`, { method: "DELETE" });
      await renderPortal();
    } catch (error) {
      row.querySelector("[data-save-message]").textContent = error.message;
      deleteButton.disabled = false;
    }
  }));
}

document.querySelectorAll("[data-auth]").forEach(button => button.addEventListener("click", () => openAuth(button.dataset.auth)));
document.querySelectorAll("[data-close]").forEach(button => button.addEventListener("click", () => button.closest("dialog").close()));
document.querySelector("#tab-login").addEventListener("click", () => setAuthMode("login"));
document.querySelector("#tab-signup").addEventListener("click", () => setAuthMode("signup"));
document.querySelectorAll('input[name="role"]').forEach(input => input.addEventListener("change", () => setAuthMode(authMode)));
document.querySelector("#mobile-menu").addEventListener("click", event => {
  const links = document.querySelector("#nav-links");
  const open = links.classList.toggle("open");
  event.currentTarget.setAttribute("aria-expanded", String(open));
  event.currentTarget.setAttribute("aria-label", open ? "Close menu" : "Open menu");
});
document.querySelectorAll("#nav-links a").forEach(link => link.addEventListener("click", () => document.querySelector("#nav-links").classList.remove("open")));

if (window.location.protocol === "file:") {
  const video = document.querySelector("video");
  if (video) {
    video.removeAttribute("src");
    video.removeAttribute("poster");
    const offlineMessage = document.createElement("p");
    offlineMessage.className = "offline-note";
    offlineMessage.textContent = "Video preview is unavailable while the site is offline.";
    video.replaceWith(offlineMessage);
  }
}

const themeSelect = document.querySelector("#theme-select");
if (themeSelect) {
  themeSelect.value = window.JBTheme?.getChoice() || "system";
  themeSelect.addEventListener("change", event => window.JBTheme?.setChoice(event.currentTarget.value));
}

document.querySelector("#auth-form").addEventListener("submit", async event => {
  event.preventDefault();
  const submittedForm = event.currentTarget;
  const form = new FormData(submittedForm);
  const message = document.querySelector("#auth-message");
  const submit = document.querySelector("#auth-submit");
  submit.disabled = true;
  message.textContent = "";
  try {
    const payload = { email: String(form.get("email")).trim(), password: String(form.get("password")) };
    if (authMode === "signup") {
      payload.name = String(form.get("name")).trim();
      payload.role = String(form.get("role"));
    }
    const result = await api(`/api/auth/${authMode === "signup" ? "signup" : "login"}`, { method: "POST", body: JSON.stringify(payload) });
    currentUser = result.user;
    submittedForm.reset();
    authDialog.close();
    await renderPortal();
    document.querySelector(currentUser.role === "manager" ? "#manager-portal" : "#applicant-portal").scrollIntoView({ behavior: "smooth", block: "start" });
    if (currentUser.role === "applicant") {
      document.querySelector("#app-name").value = currentUser.name;
      const applications = await api("/api/applications");
      if (!applications.applications.length) {
        applicationDialog.showModal();
        await updateApplicationAvailability();
      }
    }
  } catch (error) {
    message.textContent = error.message || "Unable to sign in. Please try again.";
  } finally {
    submit.disabled = false;
  }
});

document.querySelector("#application-form").addEventListener("submit", async event => {
  event.preventDefault();
  const submittedForm = event.currentTarget;
  const form = new FormData(submittedForm);
  const message = document.querySelector("#application-message");
  const submit = event.currentTarget.querySelector("[type=submit]");
  submit.disabled = true;
  message.textContent = "";
  const payload = {
    name: String(form.get("name")).trim(),
    studentNumber: String(form.get("studentNumber")).trim(),
    phone: String(form.get("phone")).trim(),
    course: String(form.get("course")).trim(),
    studyYear: String(form.get("studyYear")),
    nsfas: String(form.get("nsfas")),
    intakeYear: Number(form.get("intakeYear")),
    consent: form.get("consent") === "on"
  };
  try {
    await api("/api/applications", { method: "POST", body: JSON.stringify(payload) });
    submittedForm.reset();
    applicationDialog.close();
    await renderPortal();
    document.querySelector("#applicant-portal").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    message.textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

document.querySelectorAll("[data-logout]").forEach(button => button.addEventListener("click", async () => {
  try { await api("/api/auth/logout", { method: "POST", body: JSON.stringify({}) }); } catch { /* Clear the local view even if the network is unavailable. */ }
  currentUser = null;
  showPortalWithoutScroll("");
  document.querySelector("#home").scrollIntoView({ behavior: "smooth" });
}));

document.querySelector("#manager-intake-year").addEventListener("change", () => loadManagerIntakeSettings().catch(error => {
  document.querySelector("#manager-intake-message").textContent = error.message;
}));
document.querySelector("#manager-intake-save").addEventListener("click", async event => {
  const button = event.currentTarget;
  const message = document.querySelector("#manager-intake-message");
  button.disabled = true;
  message.textContent = "";
  try {
    const year = Number(document.querySelector("#manager-intake-year").value);
    await api(`/api/intakes/${year}`, {
      method: "PUT",
      body: JSON.stringify({
        isOpen: document.querySelector("#manager-intake-open").value === "open",
        capacity: Number(document.querySelector("#manager-intake-capacity").value),
        notice: document.querySelector("#manager-intake-notice").value.trim()
      })
    });
    await loadManagerIntakeSettings();
    message.textContent = "Intake settings saved. Applicants will see the updated status and notice.";
  } catch (error) {
    message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#app-intake-year").addEventListener("change", () => updateApplicationAvailability());

function showSlide(index) {
  activeSlide = (index + slides.length) % slides.length;
  const slide = slides[activeSlide];
  const image = document.querySelector("#slide-image");
  image.src = slide.src;
  image.alt = slide.alt;
  image.style.animation = "none";
  requestAnimationFrame(() => { image.style.animation = ""; });
  document.querySelector("#slide-caption").textContent = slide.caption;
  document.querySelector("#slide-count").textContent = `${String(activeSlide + 1).padStart(2, "0")} / ${String(slides.length).padStart(2, "0")}`;
}

document.querySelector("#slide-prev").addEventListener("click", () => showSlide(activeSlide - 1));
document.querySelector("#slide-next").addEventListener("click", () => showSlide(activeSlide + 1));
window.setInterval(() => showSlide(activeSlide + 1), 6500);

api("/api/auth/me").then(result => {
  currentUser = result.user;
  return renderPortal();
}).catch(() => {});

getIntakes().then(updatePublicIntake).catch(() => {});
