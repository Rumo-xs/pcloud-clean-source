window.showLoading = function() {
    document.getElementById('globalLoading')?.classList.add('active');
};
window.hideLoading = function() {
    document.getElementById('globalLoading')?.classList.remove('active');
};
