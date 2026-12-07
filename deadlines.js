// ScholarHub - live deadlines from the server.
// Updates the scholarship cards and dropdown. Closed scholarships cannot be chosen.
(async function () {
    const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

    function pretty(iso) {
        const [y, m, d] = iso.split('-').map(Number);
        return `${MONTHS[m - 1]} ${String(d).padStart(2, '0')}, ${y}`;
    }

    let data;
    try {
        const res = await fetch('/api/scholarships');
        if (!res.ok) throw new Error('Server error');
        data = await res.json();
    } catch (err) {
        console.warn('Deadlines could not be loaded.');
        return;
    }

    const byName = {};
    data.scholarships.forEach(s => { byName[s.name] = s; });

    // Scholarship cards: show the live deadline and dim closed ones.
    document.querySelectorAll('#scholarGrid .scholar-card').forEach(card => {
        const title = card.querySelector('h3');
        const s = title && byName[title.textContent.trim()];
        if (!s) return;

        const box = card.querySelector('.meta div:last-child');
        if (box) {
            box.innerHTML = `<small>Deadline</small>${s.open ? pretty(s.deadline) : 'Closed (' + pretty(s.deadline) + ')'}`;
        }
        card.style.opacity = s.open ? '' : '0.6';
    });

    // Dropdown: closed scholarships stay visible but cannot be selected.
    document.querySelectorAll('#scholarship option').forEach(opt => {
        const name = opt.value;
        const s = byName[name];
        if (s && !s.open) {
            opt.disabled = true;
            opt.textContent = `${name} (closed)`;
        }
    });
})();