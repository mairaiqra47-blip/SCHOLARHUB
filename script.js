// ScholarHub - behaviour (navbar, animations, filters, form)
// ---------- Navbar: shadow on scroll, mobile menu ----------
const navbar = document.getElementById('navbar');
const navLinks = document.getElementById('navLinks');
const menuToggle = document.getElementById('menuToggle');

menuToggle.addEventListener('click', () => navLinks.classList.toggle('open'));
navLinks.querySelectorAll('a').forEach(a => a.addEventListener('click', () => navLinks.classList.remove('open')));

// ---------- Scroll effects ----------
const toTop = document.getElementById('toTop');
window.addEventListener('scroll', () => {
    navbar.classList.toggle('scrolled', window.scrollY > 20);
    toTop.classList.toggle('show', window.scrollY > 600);
});
toTop.addEventListener('click', () => window.scrollTo({ top: 0, behavior: 'smooth' }));

// Active link highlight
const sections = document.querySelectorAll('section[id], header[id]');
const navAnchors = document.querySelectorAll('.nav-links a');
window.addEventListener('scroll', () => {
    let current = 'home';
    sections.forEach(s => { if (window.scrollY >= s.offsetTop - 160) current = s.id; });
    navAnchors.forEach(a => a.classList.toggle('active', a.getAttribute('href') === '#' + current));
});

// ---------- Reveal on scroll ----------
const revealObserver = new IntersectionObserver((entries) => {
    entries.forEach(entry => {
        if (entry.isIntersecting) {
            entry.target.classList.add('visible');
            revealObserver.unobserve(entry.target);
        }
    });
}, { threshold: 0.15 });
document.querySelectorAll('.reveal').forEach(el => revealObserver.observe(el));

// ---------- Animated counters ----------
const counters = document.querySelectorAll('[data-count]');
const counterObserver = new IntersectionObserver((entries) => {
    entries.forEach(entry => {
        if (!entry.isIntersecting) return;
        const el = entry.target;
        const target = +el.dataset.count;
        const suffix = el.dataset.suffix || '';
        const duration = 1800;
        const start = performance.now();
        const step = (now) => {
            const progress = Math.min((now - start) / duration, 1);
            const eased = 1 - Math.pow(1 - progress, 3);
            el.textContent = Math.floor(eased * target).toLocaleString() + suffix;
            if (progress < 1) requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
        counterObserver.unobserve(el);
    });
}, { threshold: 0.5 });
counters.forEach(c => counterObserver.observe(c));

// ---------- Dashboard progress bars ----------
const progressObserver = new IntersectionObserver((entries) => {
    entries.forEach(entry => {
        if (!entry.isIntersecting) return;
        entry.target.querySelectorAll('span[data-width]').forEach(bar => {
            bar.style.width = bar.dataset.width;
        });
        progressObserver.unobserve(entry.target);
    });
}, { threshold: 0.3 });
document.querySelectorAll('.progress-list').forEach(el => progressObserver.observe(el));

// ---------- Scholarship filters ----------
const filterBtns = document.querySelectorAll('.filter-btn');
const cards = document.querySelectorAll('#scholarGrid .scholar-card');
filterBtns.forEach(btn => {
    btn.addEventListener('click', () => {
        filterBtns.forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        const filter = btn.dataset.filter;
        cards.forEach(card => {
            const show = filter === 'all' || card.dataset.category === filter;
            card.style.display = show ? '' : 'none';
        });
    });
});

// ---------- FAQ accordion ----------
document.querySelectorAll('.faq-item').forEach(item => {
    const btn = item.querySelector('.faq-q');
    const answer = item.querySelector('.faq-a');
    btn.addEventListener('click', () => {
        const isOpen = item.classList.contains('open');
        document.querySelectorAll('.faq-item').forEach(i => {
            i.classList.remove('open');
            i.querySelector('.faq-a').style.maxHeight = null;
        });
        if (!isOpen) {
            item.classList.add('open');
            answer.style.maxHeight = answer.scrollHeight + 'px';
        }
    });
});

// ---------- Form validation & submission ----------
const form = document.getElementById('applyForm');
const submitBtn = document.getElementById('submitBtn');

const rules = {
    name: v => v.trim().length >= 3,
    email: v => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v.trim()),
    program: v => v !== '',
    gpa: v => v !== '' && +v >= 0 && +v <= 4,
    scholarship: v => v !== ''
};

function validateField(wrapper) {
    const key = wrapper.dataset.field;
    const input = wrapper.querySelector('input, select, textarea');
    const valid = rules[key](input.value);
    wrapper.classList.toggle('invalid', !valid);
    return valid;
}

form.querySelectorAll('.field[data-field]').forEach(wrapper => {
    const input = wrapper.querySelector('input, select');
    input.addEventListener('blur', () => validateField(wrapper));
    input.addEventListener('input', () => { if (wrapper.classList.contains('invalid')) validateField(wrapper); });
});

form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const wrappers = [...form.querySelectorAll('.field[data-field]')];
    const allValid = wrappers.map(validateField).every(Boolean);
    if (!allValid) {
        wrappers.find(w => w.classList.contains('invalid'))?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        return;
    }

    const payload = {
        name: document.getElementById('name').value.trim(),
        email: document.getElementById('email').value.trim(),
        program: document.getElementById('program').value,
        gpa: document.getElementById('gpa').value,
        scholarship: document.getElementById('scholarship').value,
        statement: document.getElementById('message').value.trim()
    };

    submitBtn.disabled = true;
    submitBtn.textContent = 'Submitting...';

    try {
        const response = await fetch('/api/apply', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        if (!response.ok) {
            const result = await response.json();
            alert(result.error || 'Something went wrong. Please check your details.');
            submitBtn.disabled = false;
            submitBtn.textContent = 'Submit Application';
            return;
        }
    } catch (err) {
        alert('Could not reach the server. Is app.py still running?');
        submitBtn.disabled = false;
        submitBtn.textContent = 'Submit Application';
        return;
    }
    document.getElementById('formContent').style.display = 'none';
    document.getElementById('successMsg').classList.add('show');
});
// Scholarships from the website. Names must match the database exactly.
// Deadline format: YYYY-MM-DD. open: true = Open, false = Not open.
// amount is shown in the admin panel only. It is not saved to the database.
const SUGGESTED = [
    { name: "Excellence Scholarship", deadline: "2027-03-30", open: true, amount: "PKR 5,000" },
    { name: "Future Hope Grant", deadline: "2027-04-15", open: true, amount: "PKR 3,000" },
    { name: "Athletic Achievers Award", deadline: "2027-05-10", open: true, amount: "PKR 2,000" },
    { name: "Innovation Research Fund", deadline: "2027-06-01", open: true, amount: "PKR 4,500" },
    { name: "Dean's Leadership Scholarship", deadline: "2027-07-20", open: true, amount: "PKR 2,500" },
    { name: "Community Care Bursary", deadline: "2027-08-05", open: true, amount: "PKR 1,500" }
];

// ---------- Footer year ----------
document.getElementById('year').textContent = new Date().getFullYear();