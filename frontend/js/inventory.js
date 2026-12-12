(() => {
  const API_BASE_URL = 'http://127.0.0.1:8000';
  const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const MAX_DIMENSION_CM = 1000;
  const themeKey = 'smartcargo-ai-theme';
  const dialog = window.SmartCargoDialog;

  const $ = (id) => document.getElementById(id);
  const themeToggle = $('theme-toggle');
  const loadingState = $('inventory-loading');
  const invalidState = $('inventory-invalid');
  const notFoundState = $('inventory-not-found');
  const errorState = $('inventory-error');
  const errorMessage = $('inventory-error-message');
  const retryButton = $('retry-inventory');
  const content = $('inventory-content');
  const sessionStatus = $('session-status');
  const refreshSessionButton = $('refresh-session');
  const sessionRefreshStatus = $('session-refresh-status');
  const sessionIdField = $('session-id');
  const imageCountField = $('session-image-count');
  const cartonCountField = $('session-carton-count');
  const imageGallery = $('image-gallery');
  const imageUnavailable = $('inventory-image-unavailable');
  const showOtherBoxes = $('show-other-boxes');
  const saveAllDimensionsButton = $('save-all-dimensions');
  const dimensionsFeedback = $('dimensions-feedback');
  const confirmationReadiness = $('confirmation-readiness');
  const confirmationFeedback = $('confirmation-feedback');
  const confirmInventoryButton = $('confirm-inventory');
  const configureLoadingAreaLink = $('configure-loading-area');
  const imageLightbox = $('image-lightbox');
  const lightboxClose = $('lightbox-close');
  const lightboxImage = $('lightbox-image');
  const lightboxCaption = $('lightbox-caption');
  const cartonsCount = $('cartons-section-count');
  const cartonList = $('carton-list');
  const cartonEmpty = $('carton-empty');
  const selectedPanel = $('selected-carton-panel');
  const selectedId = $('selected-carton-id');
  const selectedReviewStatus = $('selected-review-status');
  const selectedSource = $('selected-carton-source');
  const selectedConfidence = $('selected-carton-confidence');
  const selectedCurrentBox = $('selected-current-box');
  const selectedOriginalBox = $('selected-original-box');
  const cartonClassInput = $('carton-class-input');
  const bboxInputs = {
    x1: $('bbox-x1'), y1: $('bbox-y1'), x2: $('bbox-x2'), y2: $('bbox-y2'),
  };
  const draftNote = $('carton-draft-note');
  const editFeedback = $('carton-edit-feedback');
  const saveEditButton = $('save-carton-edit');
  const resetEditButton = $('reset-carton-edit');
  const verifyButton = $('verify-carton');
  const removeButton = $('remove-carton');
  const editForm = $('carton-edit-form');
  const addToggle = $('add-carton-toggle');
  const addForm = $('add-carton-form');
  const addClassInput = $('new-carton-class');
  const addBboxInputs = {
    x1: $('new-bbox-x1'), y1: $('new-bbox-y1'), x2: $('new-bbox-x2'), y2: $('new-bbox-y2'),
  };
  const addFeedback = $('add-carton-feedback');
  const addSubmit = $('add-carton-submit');
  const addCancel = $('add-carton-cancel');

  let isLoading = false;
  let mutationInProgress = false;
  let dimensionSaveInProgress = false;
  let confirmationInProgress = false;
  let session = null;
  let selectedCartonId = null;
  let showAllBoundingBoxes = true;
  const unsavedDrafts = new Map();
  const dimensionDrafts = new Map();
  const imageUrls = new Map();
  const imageRecordsById = new Map();
  let dimensionInputsByCartonId = new Map();
  const imageActionMessages = new Map();
  let firstIncompleteDimension = null;
  let reviewingImageId = null;
  let cartonRowsByImageId = new Map();
  let cartonScrollContainersByImageId = new Map();
  const galleryScrollPositions = new Map();
  let lightboxTrigger = null;
  const inventoryId = new URLSearchParams(window.location.search).get('inventory_id');
  const dimensionDraftStorageKey = `smartcargo-dimension-drafts:${inventoryId || 'invalid'}`;

  try {
    const savedDrafts = JSON.parse(sessionStorage.getItem(dimensionDraftStorageKey) || '{}');
    if (savedDrafts && typeof savedDrafts === 'object' && !Array.isArray(savedDrafts)) {
      Object.entries(savedDrafts).forEach(([cartonId, values]) => {
        if (typeof cartonId === 'string' && values && typeof values === 'object') dimensionDrafts.set(cartonId, values);
      });
    }
  } catch (_) { /* Drafts remain available in memory if sessionStorage is unavailable. */ }

  function setTheme(theme) {
    const selected = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.dataset.theme = selected;
    if (themeToggle) {
      themeToggle.setAttribute('aria-label', `Switch to ${selected === 'light' ? 'dark' : 'light'} theme`);
      themeToggle.setAttribute('aria-pressed', String(selected === 'dark'));
    }
    try { localStorage.setItem(themeKey, selected); } catch (_) { /* Storage can be unavailable. */ }
  }

  let savedTheme = 'light';
  try { savedTheme = localStorage.getItem(themeKey) || 'light'; } catch (_) { /* Keep the light default. */ }
  setTheme(savedTheme);
  themeToggle?.addEventListener('click', () => {
    setTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light');
  });

  function createElement(tag, className = '', text = '') {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== '') element.textContent = String(text);
    return element;
  }

  function displayState(state) {
    loadingState.hidden = state !== 'loading';
    invalidState.hidden = state !== 'invalid';
    notFoundState.hidden = state !== 'not-found';
    errorState.hidden = state !== 'error';
    content.hidden = state !== 'ready';
  }

  function setFeedback(element, message, state = 'info') {
    element.textContent = message;
    element.dataset.state = state;
    element.hidden = false;
  }

  function clearFeedback(element) {
    element.textContent = '';
    element.hidden = true;
    delete element.dataset.state;
  }

  function addDetail(parent, label, value) {
    const row = createElement('div');
    row.append(createElement('dt', '', label), createElement('dd', '', value));
    parent.append(row);
  }

  function getCartons() {
    return Array.isArray(session?.cartons) ? session.cartons : [];
  }

  function getSelectedCarton() {
    return getCartons().find((carton) => carton.carton_id === selectedCartonId) || null;
  }

  function isReadOnly() {
    return !session || !['draft', 'confirmed'].includes(session.status);
  }

  function cartonDisplayName(cartonId) {
    const cartonIndex = getCartons().findIndex((carton) => carton.carton_id === cartonId);
    const carton = getCartons()[cartonIndex];
    const image = getImages().find((item) => item.image_id === carton?.source_image_id
      || (!carton?.source_image_id && item.image_id === session?.primary_image_id));
    const imageName = image?.original_filename ? `${image.original_filename} · ` : '';
    return `${imageName}Carton ${cartonIndex + 1}`;
  }

  function confirmationRequirements() {
    const issues = [];
    if (!Number.isInteger(session?.carton_count) || session.carton_count !== getCartons().length) {
      issues.push('The carton list is incomplete. Refresh the inventory before confirming.');
    }
    for (const carton of getCartons()) {
      const label = cartonDisplayName(carton.carton_id);
      if (carton.review_status !== 'verified') issues.push(`${label}: carton review is pending.`);
      const dimensions = carton.dimensions;
      if (!dimensions) {
        issues.push(`${label}: length, width, and height have not been saved.`);
      } else {
        const missingAxes = ['length', 'width', 'height'].filter((axis) => {
          const value = dimensions[axis];
          return typeof value !== 'number' || !Number.isFinite(value)
            || value <= 0 || value > MAX_DIMENSION_CM;
        });
        if (missingAxes.length) issues.push(`${label}: complete ${missingAxes.join(', ')} dimensions.`);
        if (dimensions.verification_status !== 'verified') {
          issues.push(`${label}: verification for length, width, and height is pending.`);
        }
        if (!validAxisProvenance(dimensions.axis_provenance)) {
          issues.push(`${label}: dimension provenance is incomplete or invalid.`);
        }
      }
    }

    const hasUnsavedCartonEdits = [...unsavedDrafts].some(([cartonId, values]) => {
      const carton = getCartons().find((item) => item.carton_id === cartonId);
      return carton && formIsDirty(carton, values);
    });
    const hasUnsavedDimensionEdits = [...dimensionDrafts].some(([cartonId, values]) => {
      const carton = getCartons().find((item) => item.carton_id === cartonId);
      return carton && dimensionDraftIsDirty(carton, values);
    });
    if (hasUnsavedCartonEdits) issues.push('Save or discard unsaved carton edits before confirming.');
    if (hasUnsavedDimensionEdits) issues.push('Save or discard unsaved dimension edits before confirming.');
    return issues;
  }

  function validAxisProvenance(provenance) {
    // The backend exposes one verification status for the complete L/W/H set;
    // axis provenance identifies the source and estimate flag for each value.
    // Legacy records may omit provenance, but a supplied partial set is unsafe.
    if (provenance === undefined || provenance === null) return true;
    return ['length', 'width', 'height'].every((axis) => {
      const value = provenance[axis];
      if (!value || typeof value !== 'object' || typeof value.is_estimate !== 'boolean') return false;
      if (Object.prototype.hasOwnProperty.call(value, 'verification_status')
        && value.verification_status !== 'verified') return false;
      if (value.source === 'manual') return value.is_estimate === false;
      if (value.source === 'opencv_planar_estimate' || value.source === 'ai') return value.is_estimate === true;
      return false;
    });
  }

  function updateConfirmationControls() {
    if (!session || !confirmationReadiness) return;
    const confirmed = session.status === 'confirmed';
    const issues = confirmationRequirements();
    confirmInventoryButton.hidden = confirmed;
    confirmInventoryButton.disabled = confirmed || issues.length > 0 || mutationInProgress
      || dimensionSaveInProgress || confirmationInProgress || isLoading;
    const canConfigure = confirmed && issues.length === 0 && !mutationInProgress
      && !dimensionSaveInProgress && !confirmationInProgress;
    configureLoadingAreaLink.hidden = !canConfigure;
    if (canConfigure && UUID_PATTERN.test(session.inventory_id || '')) {
      configureLoadingAreaLink.href = `loading-area.html?inventory_id=${encodeURIComponent(session.inventory_id)}`;
    } else {
      configureLoadingAreaLink.removeAttribute('href');
    }

    const cartons = getCartons();
    const readyCount = cartons.filter((carton) => carton.review_status === 'verified'
      && carton.dimensions
      && ['length', 'width', 'height'].every((axis) => typeof carton.dimensions[axis] === 'number'
        && Number.isFinite(carton.dimensions[axis]) && carton.dimensions[axis] > 0 && carton.dimensions[axis] <= MAX_DIMENSION_CM)
      && carton.dimensions.verification_status === 'verified'
      && validAxisProvenance(carton.dimensions.axis_provenance)
      && !dimensionDraftIsDirty(carton)
      && !unsavedDrafts.has(carton.carton_id)
      && !(carton.carton_id === selectedCartonId && formIsDirty(carton))).length;
    if (confirmed && issues.length) {
      confirmationReadiness.textContent = 'Inventory is confirmed using its saved data. Save or discard your local edits before configuring the loading area.';
    } else if (confirmed) {
      confirmationReadiness.textContent = 'Inventory confirmed. It is ready for loading-area configuration.';
    } else if (issues.length) {
      confirmationReadiness.textContent = `${readyCount} of ${cartons.length} cartons ready. ${issues.join(' ')}`;
    } else if (getCartons().length === 0) {
      confirmationReadiness.textContent = 'This inventory has no cartons. The backend allows empty inventories to be confirmed.';
    } else {
      confirmationReadiness.textContent = `${readyCount} of ${cartons.length} cartons ready. All cartons have verified review and complete, verified dimensions.`;
    }
  }

  function confirmationErrorMessage(response, payload) {
    const detail = payload?.detail;
    if (response.status === 409 && detail && typeof detail === 'object') {
      const failures = Array.isArray(detail.carton_failures) ? detail.carton_failures : [];
      if (failures.length) {
        const reasonLabels = {
          carton_review_pending: 'carton review is pending',
          dimensions_missing: 'dimensions have not been entered',
          dimensions_incomplete: 'dimensions are incomplete',
          dimension_verification_pending: 'dimension verification is pending',
        };
        const failureText = failures.map((failure) => {
          const reasons = Array.isArray(failure.reasons) ? failure.reasons : [];
          const message = reasons.map((reason) => reasonLabels[reason] || 'does not meet confirmation requirements');
          if (Array.isArray(failure.missing_axes) && failure.missing_axes.length) {
            message.push(`missing ${failure.missing_axes.join(', ')}`);
          }
          return `${cartonDisplayName(failure.carton_id)}: ${[...new Set(message)].join('; ')}.`;
        });
        return `The backend could not confirm this inventory. ${failureText.join(' ')}`;
      }
      if (typeof detail.message === 'string') return detail.message;
    }
    if (typeof detail === 'string') return detail;
    if (response.status === 404) return 'The inventory session was not found. Refresh the session and try again.';
    if (response.status === 409) return 'The inventory is not ready or has already changed. Refresh the session to check its status.';
    if (response.status === 422) return 'The inventory confirmation request was invalid. Refresh the session and try again.';
    if (response.status === 503) return 'The inventory service is unavailable. Check the backend and retry.';
    return `Could not confirm this inventory. The service returned HTTP ${response.status}.`;
  }

  async function confirmInventory() {
    if (confirmationInProgress || mutationInProgress || dimensionSaveInProgress || !session
      || isLoading || session.status !== 'draft') return;
    const issues = confirmationRequirements();
    if (issues.length) {
      updateConfirmationControls();
      return;
    }

    confirmationInProgress = true;
    mutationInProgress = true;
    clearFeedback(confirmationFeedback);
    setFeedback(confirmationFeedback, 'Refreshing inventory and checking confirmation requirements…');
    updateConfirmationControls();
    refreshSessionButton.disabled = true;
    try {
      const refreshed = await fetchSession();
      if (!refreshed) {
        setFeedback(confirmationFeedback, 'The latest inventory could not be loaded. Your saved drafts are preserved; refresh the session before trying again.', 'error');
        return;
      }
      if (session.status === 'confirmed') {
        setFeedback(confirmationFeedback, 'This inventory was already confirmed. Configure the loading area when you are ready.', 'success');
        return;
      }
      const currentIssues = confirmationRequirements();
      if (currentIssues.length) {
        setFeedback(confirmationFeedback, `Inventory is not ready to confirm. ${currentIssues.join(' ')}`, 'error');
        updateConfirmationControls();
        return;
      }
      const confirmedByUser = await dialog.confirm({
        title: 'Confirm inventory?',
        message: 'This inventory will be confirmed for packing. Later carton or dimension changes will reopen it and require the relevant review and confirmation steps again.',
        confirmLabel: 'Confirm Inventory',
        cancelLabel: 'Keep Editing',
        tone: 'warning',
      });
      if (!confirmedByUser) {
        clearFeedback(confirmationFeedback);
        return;
      }
      setFeedback(confirmationFeedback, 'Confirming inventory…');
      const response = await fetch(`${API_BASE_URL}/api/v1/inventory/sessions/${encodeURIComponent(inventoryId)}/confirm`, {
        method: 'POST',
        headers: { Accept: 'application/json' },
      });
      const payload = await readResponse(response);
      if (!response.ok) {
        setFeedback(confirmationFeedback, confirmationErrorMessage(response, payload), 'error');
        const current = await fetchSession();
        if (current && session.status === 'confirmed') {
          setFeedback(confirmationFeedback, 'This inventory was already confirmed. Configure the loading area when you are ready.', 'success');
        }
        return;
      }
      if (!validateSession(payload) || payload.inventory_id.toLowerCase() !== inventoryId.toLowerCase()
        || payload.status !== 'confirmed') {
        setFeedback(confirmationFeedback, 'The confirmation response could not be validated. Refresh the session before continuing.', 'warning');
        await fetchSession();
        return;
      }
      session = payload;
      clearFeedback(sessionRefreshStatus);
      updateConfirmationControls();
      const loaded = await fetchSession();
      if (loaded && session.status === 'confirmed') {
        setFeedback(confirmationFeedback, 'Inventory confirmed. Continue to configure the loading area when you are ready.', 'success');
      } else {
        setFeedback(confirmationFeedback, 'Inventory was confirmed, but the refreshed session could not be loaded. Use Refresh Session to verify before continuing.', 'warning');
      }
    } catch (error) {
      const loaded = await fetchSession();
      if (loaded && session.status === 'confirmed') {
        setFeedback(confirmationFeedback, 'Inventory confirmed. Continue to configure the loading area when you are ready.', 'success');
      } else {
        setFeedback(confirmationFeedback, error instanceof TypeError
          ? 'The confirmation result could not be reached. Refresh the session before retrying; the backend may have completed the request.'
          : 'The confirmation result could not be verified. Refresh the session before continuing.', 'error');
      }
    } finally {
      confirmationInProgress = false;
      setMutationBusy(false);
    }
  }

  function validBoundingBox(box, imageWidth, imageHeight) {
    if (!box || !['x1', 'y1', 'x2', 'y2'].every((key) => Number.isFinite(box[key]))) return false;
    return box.x1 >= 0 && box.y1 >= 0
      && box.x1 < box.x2 && box.y1 < box.y2
      && box.x2 <= imageWidth && box.y2 <= imageHeight;
  }

  function boundingBoxText(box) {
    if (!box) return 'Not set';
    return `x1 ${box.x1}, y1 ${box.y1}, x2 ${box.x2}, y2 ${box.y2} px`;
  }

  function getImages() {
    if (Array.isArray(session?.images) && session.images.length) return session.images;
    if (session?.primary_image_id && UUID_PATTERN.test(session.primary_image_id)) {
      return [{
        image_id: session.primary_image_id,
        original_filename: 'Original cargo image',
        image_width: session.image_width,
        image_height: session.image_height,
        model_name: session.model_name,
        carton_count: getCartons().length,
      }];
    }
    return [];
  }

  function cartonsForImage(image) {
    return getCartons().filter((carton) => carton.source_image_id === image.image_id
      || (!carton.source_image_id && image.image_id === session?.primary_image_id));
  }

  function imageReviewComplete(cartons) {
    return cartons.length > 0 && cartons.every((carton) => carton.review_status === 'verified'
      && carton.dimensions?.verification_status === 'verified'
      && ['length', 'width', 'height'].every((axis) => typeof carton.dimensions?.[axis] === 'number'
        && Number.isFinite(carton.dimensions[axis]) && carton.dimensions[axis] > 0 && carton.dimensions[axis] <= MAX_DIMENSION_CM)
      && !cartonHasUnsavedChanges(carton));
  }

  function cartonHasUnsavedChanges(carton) {
    const dimensionDraft = dimensionDrafts.get(carton.carton_id);
    return Boolean((dimensionDraft && dimensionDraftIsDirty(carton, dimensionDraft))
      || unsavedDrafts.has(carton.carton_id)
      || (carton.carton_id === selectedCartonId && formIsDirty(carton)));
  }

  function imageReviewState(image, cartons = cartonsForImage(image)) {
    if (!cartons.length) return 'Needs cartons';
    if (cartons.some(cartonHasUnsavedChanges)) return 'Changes not saved';
    const hasCompleteDimensions = cartons.every((carton) => ['length', 'width', 'height'].every((axis) => {
      const value = carton.dimensions?.[axis];
      return typeof value === 'number' && Number.isFinite(value) && value > 0 && value <= MAX_DIMENSION_CM;
    }));
    if (!hasCompleteDimensions) return 'Needs dimensions';
    return imageReviewComplete(cartons) ? 'Ready' : 'Needs review';
  }

  function updateImageReviewPresentation(image) {
    const card = [...(imageGallery.children || [])].find((item) => item.dataset.imageId === image.image_id);
    if (!card) return;
    const actions = [...(card.children || [])].find((item) => item.className === 'image-carton-actions');
    if (!actions) return;
    const state = [...(actions.children || [])].find((item) => item.className === 'image-review-state');
    const button = [...(actions.children || [])].find((item) => item.className.includes('image-complete-review-button'));
    const cartons = cartonsForImage(image);
    const ready = imageReviewComplete(cartons);
    if (state) {
      state.textContent = imageReviewState(image, cartons);
      state.dataset.state = ready ? 'ready' : 'warning';
    }
    if (button) {
      button.textContent = reviewingImageId === image.image_id
        ? 'Reviewing…' : ready ? 'Image Review Complete' : 'Complete Image Review';
      button.disabled = isReadOnly() || mutationInProgress || dimensionSaveInProgress || !cartons.length || ready;
      button.setAttribute('aria-busy', String(reviewingImageId === image.image_id));
    }
  }

  function showImageNeedsRecompletion(imageId, message = 'Changes made. Save and complete image review again.') {
    const image = getImages().find((item) => item.image_id === imageId);
    if (!image) return;
    setImageActionMessage(imageId, message, 'warning');
    updateImageReviewPresentation(image);
  }

  function persistDimensionDrafts() {
    try {
      sessionStorage.setItem(dimensionDraftStorageKey, JSON.stringify(Object.fromEntries(dimensionDrafts)));
    } catch (_) { /* Keep the current edit session functional without persistence. */ }
  }

  function dimensionValuesFor(carton) {
    const draft = dimensionDrafts.get(carton.carton_id);
    if (draft) return { ...draft };
    const dimensions = carton.dimensions || {};
    return {
      length: dimensions.length === undefined || dimensions.length === null ? '' : String(dimensions.length),
      width: dimensions.width === undefined || dimensions.width === null ? '' : String(dimensions.width),
      height: dimensions.height === undefined || dimensions.height === null ? '' : String(dimensions.height),
    };
  }

  function dimensionDraftIsDirty(carton, values = dimensionValuesFor(carton)) {
    const saved = carton.dimensions || {};
    return ['length', 'width', 'height'].some((axis) => {
      const current = String(values[axis] ?? '').trim();
      const original = saved[axis] === undefined || saved[axis] === null ? '' : String(saved[axis]);
      if (current === original) return false;
      if (!current || !original) return true;
      const currentNumber = Number(current);
      const originalNumber = Number(original);
      return !Number.isFinite(currentNumber) || !Number.isFinite(originalNumber) || currentNumber !== originalNumber;
    });
  }

  function setCartonSelectionClasses() {
    overlayElementsByCartonId.forEach((elements, cartonId) => {
      const selected = cartonId === selectedCartonId;
      elements.forEach((element) => {
        element.setAttribute('class', selected ? 'is-selected' : '');
        element.style.display = showAllBoundingBoxes || selected ? '' : 'none';
      });
    });
    dimensionRowsByCartonId.forEach((row, cartonId) => {
      const selected = cartonId === selectedCartonId;
      row.dataset.selected = String(selected);
      row.className = `dimension-carton${selected ? ' is-selected' : ''}`;
    });
  }

  let overlayElementsByCartonId = new Map();
  let dimensionRowsByCartonId = new Map();

  function renderBoundingBoxes() {
    setCartonSelectionClasses();
  }

  function buildImageOverlay(svg, image, cartons) {
    svg.setAttribute('viewBox', `0 0 ${image.image_width} ${image.image_height}`);
    svg.setAttribute('preserveAspectRatio', 'none');
    svg.setAttribute('role', 'group');
    svg.setAttribute('aria-label', `Numbered carton boxes for ${image.original_filename || 'source image'}`);
    cartons.forEach((carton, index) => {
      const box = carton.bounding_box;
      if (!validBoundingBox(box, image.image_width, image.image_height)) return;
      const marker = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      marker.setAttribute('class', carton.carton_id === selectedCartonId ? 'is-selected' : '');
      marker.setAttribute('data-carton-id', carton.carton_id);
      marker.style.display = showAllBoundingBoxes || carton.carton_id === selectedCartonId ? '' : 'none';
      marker.setAttribute('tabindex', '0');
      marker.setAttribute('role', 'button');
      marker.setAttribute('aria-label', `Select Carton ${index + 1}, ${carton.class_name || 'Carton'}`);
      marker.addEventListener('click', (event) => {
        event.stopPropagation?.();
        selectCarton(carton.carton_id);
      });
      marker.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          selectCarton(carton.carton_id);
        }
      });
      const shape = document.createElementNS('http://www.w3.org/2000/svg', 'polygon');
      shape.setAttribute('points', `${box.x1},${box.y1} ${box.x2},${box.y1} ${box.x2},${box.y2} ${box.x1},${box.y2}`);
      const labelX = Math.max(0, Math.min(box.x1, image.image_width - 25));
      const labelY = Math.max(0, Math.min(box.y1, image.image_height - 25));
      const tag = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
      tag.setAttribute('x', labelX);
      tag.setAttribute('y', labelY);
      tag.setAttribute('width', '25');
      tag.setAttribute('height', '23');
      tag.setAttribute('rx', '5');
      const number = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      number.setAttribute('x', labelX + 12.5);
      number.setAttribute('y', labelY + 16);
      number.setAttribute('text-anchor', 'middle');
      number.textContent = String(index + 1);
      const title = document.createElementNS('http://www.w3.org/2000/svg', 'title');
      title.textContent = `Carton ${index + 1}`;
      marker.append(title, shape, tag, number);
      svg.append(marker);
      const matching = overlayElementsByCartonId.get(carton.carton_id) || [];
      matching.push(marker);
      overlayElementsByCartonId.set(carton.carton_id, matching);
    });
  }

  function openLightbox(image, imageUrl) {
    if (!imageUrl) return;
    lightboxTrigger = document.activeElement;
    lightboxImage.src = imageUrl;
    lightboxCaption.textContent = `${image.original_filename || 'Cargo image'} · ${image.image_width} × ${image.image_height} px`;
    imageLightbox.hidden = false;
    lightboxClose.focus?.();
  }

  function closeLightbox() {
    imageLightbox.hidden = true;
    lightboxImage.removeAttribute('src');
    lightboxTrigger?.focus?.();
    lightboxTrigger = null;
  }

  async function removeImage(image) {
    if (mutationInProgress || isReadOnly()) return;
    const related = cartonsForImage(image);
    const hasUnsavedEdits = related.some((carton) => dimensionDrafts.has(carton.carton_id) || unsavedDrafts.has(carton.carton_id));
    const filename = image.original_filename || 'this source image';
    const confirmMessage = related.length
      ? `This image contains ${related.length} associated carton${related.length === 1 ? '' : 's'}. Deleting it will also remove its associated cartons and dimension records. This action cannot be undone.${hasUnsavedEdits ? ' Unsaved carton or dimension edits will also be discarded.' : ''}`
      : `This image has no associated cartons. Delete ${filename}? This action cannot be undone.`;
    const keepGoing = await dialog.confirm({
      title: 'Delete this image?',
      message: confirmMessage,
      details: [filename],
      confirmLabel: 'Delete Image',
      cancelLabel: 'Cancel',
      tone: 'danger',
    });
    if (!keepGoing) return;
    mutationInProgress = true;
    refreshSessionButton.disabled = true;
    renderImageGallery();
    updateConfirmationControls();
    setFeedback(dimensionsFeedback, `Removing ${filename}…`);
    try {
      const imagePath = `${API_BASE_URL}/api/v1/inventory/sessions/${encodeURIComponent(inventoryId)}/images/${encodeURIComponent(image.image_id)}`;
      let cascade = related.length > 0;
      let response = await fetch(`${imagePath}${cascade ? '?delete_cartons=true' : ''}`, {
        method: 'DELETE', headers: { Accept: 'application/json' },
      });
      let payload = await readResponse(response);
      if (response.status === 409 && !cascade && Array.isArray(payload?.detail?.carton_ids)) {
        const detail = payload?.detail;
        const associatedCount = Math.max(related.length, detail.carton_ids.length);
        const cascadeConfirmed = await dialog.confirm({
          title: 'Delete this image?',
          message: `This image contains ${associatedCount} associated carton${associatedCount === 1 ? '' : 's'}. Deleting it will also remove its associated cartons and dimension records. This action cannot be undone.`,
          details: [filename],
          confirmLabel: 'Delete Image',
          cancelLabel: 'Cancel',
          tone: 'danger',
        });
        if (!cascadeConfirmed) {
          setFeedback(dimensionsFeedback, 'Image and cartons were kept.', 'info');
          return;
        }
        cascade = true;
        response = await fetch(`${imagePath}?delete_cartons=true`, {
          method: 'DELETE', headers: { Accept: 'application/json' },
        });
        payload = await readResponse(response);
      }
      if (!response.ok) {
        throw mutationError(response, payload, 'Could not delete this image. The image and cartons were kept; retry after refreshing the session.');
      }

      applySuccessfulMutation(payload?.inventory);

      const oldUrl = imageUrls.get(image.image_id);
      if (oldUrl) URL.revokeObjectURL(oldUrl);
      imageUrls.delete(image.image_id);
      imageRecordsById.delete(image.image_id);
      const imageStore = window.SmartCargoImageStore;
      let localWarning = '';
      if (imageStore && typeof imageStore.delete === 'function') {
        try { await imageStore.delete(inventoryId, image.image_id); }
        catch (_) { localWarning = ' The image was removed from the backend, but its browser copy could not be cleared.'; }
      }
      const deletedIds = new Set(related.map((carton) => carton.carton_id));
      (payload?.deleted_carton_ids || []).forEach((cartonId) => deletedIds.add(cartonId));
      deletedIds.forEach((cartonId) => {
        dimensionDrafts.delete(cartonId);
        unsavedDrafts.delete(cartonId);
      });
      persistDimensionDrafts();
      const updated = payload?.inventory;
      if (updated && validateSession(updated)) session = updated;
      const refreshed = await fetchSession({ preferredCartonId: selectedCartonId });
      if (refreshed) setFeedback(dimensionsFeedback, `Source image removed.${localWarning}`, localWarning ? 'warning' : 'success');
      else setFeedback(dimensionsFeedback, `Source image removed from the backend, but the session refresh failed.${localWarning} Refresh before continuing.`, 'warning');
    } catch (error) {
      setFeedback(dimensionsFeedback, error instanceof TypeError
        ? 'Could not confirm the image deletion result. Refresh the inventory before retrying.'
        : (error.message || 'Could not delete this image. Refresh the session and retry.'), 'error');
      await dialog.alert({
        title: error?.status === 409 ? 'Inventory changed' : 'Image change not completed',
        message: error.message || 'Could not delete this image. The backend may have rejected the request.',
        confirmLabel: 'Close', tone: 'warning',
      });
    } finally {
      mutationInProgress = false;
      refreshSessionButton.disabled = false;
      renderImageGallery();
    }
  }

  function renderDimensionForm(carton, index, image) {
    const row = createElement('article', `dimension-carton${carton.carton_id === selectedCartonId ? ' is-selected' : ''}`);
    row.dataset.dimensionCartonId = carton.carton_id;
    row.dataset.selected = String(carton.carton_id === selectedCartonId);
    dimensionRowsByCartonId.set(carton.carton_id, row);
    const imageRows = cartonRowsByImageId.get(image.image_id) || new Map();
    imageRows.set(carton.carton_id, row);
    cartonRowsByImageId.set(image.image_id, imageRows);
    const heading = createElement('div', 'dimension-carton-heading');
    const title = createElement('h3', '', `Carton ${index + 1}`);
    const sourceTag = carton.source === 'manual'
      ? createElement('span', 'carton-source-tag is-manual', 'Manually added')
      : null;
    heading.append(title);
    if (sourceTag) heading.append(sourceTag);
    row.append(heading);
    if (carton.source === 'manual' && !carton.bounding_box) row.append(createElement('p', 'manual-carton-note', 'Added manually · no image location assigned'));
    const fieldGrid = createElement('div', 'dimension-field-grid');
    const values = dimensionValuesFor(carton);
    for (const [axis, label] of [['length', 'Length'], ['width', 'Breadth'], ['height', 'Height']]) {
      const wrapper = createElement('label', 'dimension-field', `${label} (cm)`);
      const input = createElement('input', 'form-control dimension-input');
      input.type = 'number';
      input.min = '0.0001';
      input.max = '1000';
      input.step = 'any';
      input.inputMode = 'decimal';
      input.dataset.axis = axis;
      input.dataset.cartonId = carton.carton_id;
      input.value = values[axis];
      input.disabled = isReadOnly() || dimensionSaveInProgress || mutationInProgress;
      input.setAttribute('aria-label', `Carton ${index + 1} ${label} in centimetres`);
      const inputMap = dimensionInputsByCartonId.get(carton.carton_id) || {};
      inputMap[axis] = input;
      dimensionInputsByCartonId.set(carton.carton_id, inputMap);
      input.addEventListener('focus', () => selectCarton(carton.carton_id));
      input.addEventListener('click', () => selectCarton(carton.carton_id));
      input.addEventListener('input', () => {
        input.classList?.remove('is-invalid');
        input.removeAttribute?.('aria-invalid');
        const current = dimensionValuesFor(carton);
        current[axis] = input.value;
        const dirty = dimensionDraftIsDirty(carton, current);
        if (dirty) dimensionDrafts.set(carton.carton_id, current);
        else dimensionDrafts.delete(carton.carton_id);
        persistDimensionDrafts();
        status.textContent = dirty ? 'Unsaved changes' : (carton.dimensions ? 'Saved' : 'Not entered');
        status.dataset.state = dirty ? 'dirty' : 'saved';
        saveAllDimensionsButton.disabled = isReadOnly() || dimensionSaveInProgress || mutationInProgress || !hasAnyDimensionDraft();
        if (dirty) showImageNeedsRecompletion(image.image_id);
        else {
          if (imageReviewComplete(cartonsForImage(image))) clearImageActionMessage(image.image_id);
          updateImageReviewPresentation(image);
        }
        updateConfirmationControls();
      });
      wrapper.append(input);
      fieldGrid.append(wrapper);
    }
    row.append(fieldGrid);
    const footer = createElement('div', 'dimension-carton-footer');
    const status = createElement('span', 'dimension-save-state', dimensionDrafts.has(carton.carton_id) ? 'Unsaved changes' : carton.dimensions ? 'Saved' : 'Not entered');
    status.dataset.state = dimensionDrafts.has(carton.carton_id) ? 'dirty' : carton.dimensions ? 'saved' : 'missing';
    const remove = createElement('button', 'btn btn-link carton-delete-button', 'Delete');
    remove.type = 'button';
    remove.disabled = isReadOnly() || mutationInProgress || dimensionSaveInProgress;
    remove.setAttribute('aria-label', `Delete Carton ${index + 1}`);
    remove.addEventListener('click', (event) => {
      event.stopPropagation?.();
      return removeCartonRecord(carton, image, index);
    });
    footer.append(status, remove);
    row.append(footer);
    row.addEventListener('click', () => selectCarton(carton.carton_id));
    return row;
  }

  function renderImageGallery() {
    captureGalleryScrollPositions();
    imageGallery.replaceChildren();
    overlayElementsByCartonId = new Map();
    dimensionRowsByCartonId = new Map();
    dimensionInputsByCartonId = new Map();
    cartonRowsByImageId = new Map();
    cartonScrollContainersByImageId = new Map();
    const images = getImages();
    images.forEach((image) => {
      const cartons = cartonsForImage(image);
      const article = createElement('article', 'source-image-card');
      article.dataset.imageId = image.image_id;
      const header = createElement('header', 'source-image-heading');
      const identity = createElement('div', 'source-image-identity');
      identity.append(
        createElement('h2', '', image.original_filename || 'Cargo image'),
        createElement('p', 'source-image-meta', `${image.image_width} × ${image.image_height} px · ${cartons.length} carton${cartons.length === 1 ? '' : 's'}`),
      );
      const removeImageButton = createElement('button', 'image-delete-button');
      removeImageButton.type = 'button';
      removeImageButton.disabled = isReadOnly() || mutationInProgress || dimensionSaveInProgress;
      removeImageButton.setAttribute('aria-label', `Remove image ${image.original_filename || 'source image'}`);
      removeImageButton.title = 'Remove image';
      const trash = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      trash.setAttribute('viewBox', '0 0 24 24');
      trash.setAttribute('aria-hidden', 'true');
      const trashPath = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      trashPath.setAttribute('d', 'M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m3 3v7m6-7v7');
      trash.append(trashPath);
      removeImageButton.append(trash);
      removeImageButton.addEventListener('click', () => removeImage(image));
      header.append(identity, removeImageButton);
      article.append(header);

      const visual = createElement('div', 'source-image-visual');
      const src = imageUrls.get(image.image_id);
      if (src) {
        const stage = createElement('div', 'inventory-image-stage');
        const imageElement = createElement('img', 'source-image-preview');
        imageElement.src = src;
        imageElement.alt = `Original cargo image ${image.original_filename || ''}`;
        imageElement.style.aspectRatio = `${image.image_width} / ${image.image_height}`;
        const overlay = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        overlay.setAttribute('class', 'image-overlay');
        buildImageOverlay(overlay, image, cartons);
        stage.append(imageElement, overlay);
        visual.append(stage);
        const expand = createElement('button', 'image-expand-button', 'Expand image');
        expand.type = 'button';
        expand.setAttribute('aria-label', `Expand ${image.original_filename || 'cargo image'}`);
        expand.addEventListener('click', () => openLightbox(image, src));
        visual.append(expand);
      } else {
        visual.append(createElement('p', 'source-image-missing', 'Original image is unavailable in this browser. Carton records and dimensions can still be reviewed.'));
      }
      article.append(visual);
      const actions = createElement('div', 'image-carton-actions');
      const addCarton = createElement('button', 'btn btn-outline-secondary image-add-carton-button', 'Add Carton');
      addCarton.type = 'button';
      addCarton.disabled = isReadOnly() || mutationInProgress || dimensionSaveInProgress;
      addCarton.addEventListener('click', () => addManualCartonToImage(image));
      const reviewComplete = imageReviewComplete(cartons);
      const reviewState = createElement('span', 'image-review-state', imageReviewState(image, cartons));
      reviewState.dataset.state = reviewComplete ? 'ready' : 'warning';
      const completeReview = createElement('button', 'btn btn-primary image-complete-review-button', reviewingImageId === image.image_id
        ? 'Reviewing…'
        : reviewComplete ? 'Image Review Complete' : 'Complete Image Review');
      completeReview.type = 'button';
      completeReview.disabled = isReadOnly() || mutationInProgress || dimensionSaveInProgress || !cartons.length || reviewComplete;
      completeReview.setAttribute('aria-busy', String(reviewingImageId === image.image_id));
      completeReview.addEventListener('click', () => completeImageReview(image));
      actions.append(addCarton, reviewState, completeReview);
      const actionMessage = imageActionMessages.get(image.image_id) || { message: '', state: '' };
      const actionFeedback = createElement('p', 'image-action-feedback', actionMessage.message);
      if (actionMessage.state) actionFeedback.dataset.state = actionMessage.state;
      actionFeedback.setAttribute('role', 'status');
      actionFeedback.hidden = !actionFeedback.textContent;
      article.append(actions, actionFeedback);
      const forms = createElement('div', 'image-carton-dimensions');
      forms.setAttribute('role', 'region');
      forms.setAttribute('aria-label', `Carton dimension forms for ${image.original_filename || 'source image'}`);
      forms.setAttribute('tabindex', '0');
      cartonScrollContainersByImageId.set(image.image_id, forms);
      if (!cartons.length) forms.append(createElement('p', 'image-no-cartons', 'No cartons are associated with this image.'));
      cartons.forEach((carton, index) => forms.append(renderDimensionForm(carton, index, image)));
      article.append(forms);
      imageGallery.append(article);
    });
    restoreGalleryScrollPositions();
    setCartonSelectionClasses();
    saveAllDimensionsButton.disabled = isReadOnly() || dimensionSaveInProgress || mutationInProgress || !hasAnyDimensionDraft();
    updateConfirmationControls();
  }

  function captureGalleryScrollPositions() {
    cartonScrollContainersByImageId.forEach((container, imageId) => {
      const scrollTop = Number.isFinite(container.scrollTop) ? container.scrollTop : 0;
      const rows = [...(cartonRowsByImageId.get(imageId)?.entries() || [])];
      let anchorIndex = -1;
      let anchorOffset = 0;
      const containerTop = container.getBoundingClientRect?.().top;
      if (Number.isFinite(containerTop)) {
        anchorIndex = rows.findIndex(([, row]) => {
          const rect = row.getBoundingClientRect?.();
          return rect && rect.bottom > containerTop;
        });
        if (anchorIndex >= 0) anchorOffset = rows[anchorIndex][1].getBoundingClientRect().top - containerTop;
      }
      const fallbackAnchors = anchorIndex >= 0
        ? [...rows.slice(anchorIndex + 1), ...rows.slice(0, anchorIndex).reverse()].map(([id, row]) => ({
          cartonId: id,
          offset: Number.isFinite(containerTop) ? row.getBoundingClientRect?.().top - containerTop : 0,
        }))
        : [];
      galleryScrollPositions.set(imageId, {
        scrollTop,
        anchorCartonId: anchorIndex >= 0 ? rows[anchorIndex][0] : null,
        anchorOffset,
        fallbackAnchors,
      });
    });
  }

  function restoreGalleryScrollPositions() {
    cartonScrollContainersByImageId.forEach((container, imageId) => {
      const saved = galleryScrollPositions.get(imageId);
      if (!saved) return;
      container.scrollTop = saved.scrollTop;
      const rows = cartonRowsByImageId.get(imageId) || new Map();
      let targetId = saved.anchorCartonId;
      let targetOffset = saved.anchorOffset;
      if (!rows.has(targetId)) {
        const fallback = saved.fallbackAnchors.find((item) => rows.has(item.cartonId));
        targetId = fallback?.cartonId;
        targetOffset = fallback?.offset ?? saved.anchorOffset;
      }
      const row = rows.get(targetId);
      const containerTop = container.getBoundingClientRect?.().top;
      const rowRect = row?.getBoundingClientRect?.();
      if (rowRect && Number.isFinite(containerTop) && Number.isFinite(targetOffset)) {
        container.scrollTop += (rowRect.top - containerTop) - targetOffset;
      }
      const maxScroll = Number.isFinite(container.scrollHeight) && Number.isFinite(container.clientHeight)
        ? Math.max(0, container.scrollHeight - container.clientHeight)
        : container.scrollTop;
      container.scrollTop = Math.max(0, Math.min(container.scrollTop, maxScroll));
    });
  }

  function setImageActionMessage(imageId, message, state = 'info') {
    imageActionMessages.set(imageId, { message, state });
    const card = [...(imageGallery.children || [])].find((item) => item.dataset.imageId === imageId);
    const output = card ? Array.from(card.children).find((item) => item.className === 'image-action-feedback') : null;
    if (output) {
      output.textContent = message;
      output.dataset.state = state;
      output.hidden = !message;
    }
  }

  function clearImageActionMessage(imageId) {
    imageActionMessages.delete(imageId);
    const card = [...(imageGallery.children || [])].find((item) => item.dataset.imageId === imageId);
    const output = card ? Array.from(card.children).find((item) => item.className === 'image-action-feedback') : null;
    if (output) {
      output.textContent = '';
      output.hidden = true;
      delete output.dataset.state;
    }
  }

  async function addManualCartonToImage(image) {
    if (!image || mutationInProgress || dimensionSaveInProgress || isReadOnly()) return;
    setMutationBusy(true);
    setImageActionMessage(image.image_id, 'Adding a manual carton…');
    try {
      const existingIds = new Set(getCartons().map((carton) => carton.carton_id));
      const response = await fetch(`${API_BASE_URL}/api/v1/inventory/sessions/${encodeURIComponent(inventoryId)}/images/${encodeURIComponent(image.image_id)}/cartons`, {
        method: 'POST',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify({ class_name: 'Carton' }),
      });
      const payload = await readResponse(response);
      if (!response.ok) throw mutationError(response, payload, 'Could not add a carton to this image.');
      applySuccessfulMutation(payload);
      const created = payload?.cartons?.find((carton) => !existingIds.has(carton.carton_id)
        && carton.source_image_id === image.image_id && carton.source === 'manual');
      if (payload && validateSession(payload)) session = payload;
      const refreshed = await fetchSession({ preferredCartonId: created?.carton_id || selectedCartonId });
      setImageActionMessage(image.image_id, refreshed
        ? 'Manual carton added. Save its dimensions, then complete image review again.'
        : 'Carton was added, but the inventory could not be refreshed. Refresh the session to see it.', refreshed ? 'success' : 'warning');
    } catch (error) {
      if (error?.status === 409) await fetchSession();
      setImageActionMessage(image.image_id, error instanceof TypeError
        ? 'Could not confirm the add result. Refresh the session before retrying.'
        : error.message || 'Could not add a carton to this image.', 'error');
      await dialog.alert({
        title: error?.status === 409 ? 'Inventory changed' : 'Carton was not added',
        message: error.message || 'Could not add a carton to this image.',
        confirmLabel: 'Close', tone: 'warning',
      });
    } finally {
      setMutationBusy(false);
    }
  }

  async function removeCartonRecord(carton, image, index) {
    if (!carton || mutationInProgress || dimensionSaveInProgress || isReadOnly()) return;
    const hasDraft = unsavedDrafts.has(carton.carton_id) || dimensionDrafts.has(carton.carton_id);
    const confirmed = await dialog.confirm({
      title: 'Delete this carton?',
      message: `Delete Carton ${index + 1} from ${image.original_filename || 'this image'}?${hasDraft ? ' Its unsaved edits will be discarded.' : ''}`,
      confirmLabel: 'Delete Carton',
      cancelLabel: 'Keep Carton',
      tone: 'danger',
    });
    if (!confirmed) return;
    const sameImage = cartonsForImage(image);
    const currentIndex = sameImage.findIndex((entry) => entry.carton_id === carton.carton_id);
    const next = sameImage[currentIndex + 1] || sameImage[currentIndex - 1] || null;
    setMutationBusy(true);
    setImageActionMessage(image.image_id, `Deleting Carton ${index + 1}…`);
    try {
      const response = await fetch(`${API_BASE_URL}/api/v1/inventory/sessions/${encodeURIComponent(inventoryId)}/cartons/${encodeURIComponent(carton.carton_id)}`, {
        method: 'DELETE', headers: { Accept: 'application/json' },
      });
      const payload = response.status === 204 ? null : await readResponse(response);
      if (!response.ok) throw mutationError(response, payload, 'Could not delete this carton. Refresh the session and retry.');
      unsavedDrafts.delete(carton.carton_id);
      dimensionDrafts.delete(carton.carton_id);
      persistDimensionDrafts();
      applySuccessfulMutation(payload);
      const refreshed = await fetchSession({ preferredCartonId: next?.carton_id || null });
      setImageActionMessage(image.image_id, refreshed
        ? 'Carton deleted. Complete image review again for this image.'
        : 'Carton was deleted, but the session could not be refreshed. Refresh to update the gallery.', refreshed ? 'success' : 'warning');
    } catch (error) {
      if (error?.status === 409) await fetchSession();
      setImageActionMessage(image.image_id, error instanceof TypeError
        ? 'Could not confirm the delete result. Refresh the session before retrying.'
        : error.message || 'Could not delete this carton. Refresh the session and retry.', 'error');
      await dialog.alert({
        title: error?.status === 409 ? 'Inventory changed' : 'Carton was not deleted',
        message: error.message || 'Could not delete this carton.',
        confirmLabel: 'Close', tone: 'warning',
      });
    } finally {
      setMutationBusy(false);
    }
  }

  function incompleteImageDimensions(image, cartons) {
    const issues = [];
    cartons.forEach((carton, index) => {
      const dimensions = carton.dimensions;
      const values = dimensionValuesFor(carton);
      const invalidAxes = ['length', 'width', 'height'].filter((axis) => {
        const raw = String(values[axis] ?? '').trim();
        const value = Number(raw);
        return !dimensions || typeof dimensions[axis] !== 'number' || !Number.isFinite(dimensions[axis])
          || dimensions[axis] <= 0 || dimensions[axis] > MAX_DIMENSION_CM
          || !raw || !Number.isFinite(value) || value <= 0 || value > MAX_DIMENSION_CM;
      });
      if (invalidAxes.length || dimensionDraftIsDirty(carton) || dimensionDrafts.has(carton.carton_id)) {
        const issue = { image, carton, index, axes: invalidAxes.length ? invalidAxes : ['length', 'width', 'height'], dirty: dimensionDraftIsDirty(carton) || dimensionDrafts.has(carton.carton_id) };
        issues.push(issue);
      }
    });
    return issues;
  }

  async function goToDimensionIssue(issue) {
    if (!issue) return;
    const input = dimensionInputsByCartonId.get(issue.carton.carton_id)?.[issue.axes[0]];
    input?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
    input?.focus?.();
  }

  async function completeImageReview(image) {
    if (!image || mutationInProgress || dimensionSaveInProgress || isReadOnly()) return;
    const cartons = cartonsForImage(image);
    if (!cartons.length) {
      setImageActionMessage(image.image_id, 'Add at least one carton before completing this image review.', 'warning');
      return;
    }
    const dimensionIssues = incompleteImageDimensions(image, cartons);
    if (dimensionIssues.length) {
      firstIncompleteDimension = dimensionIssues[0];
      dimensionIssues.forEach((issue) => issue.axes.forEach((axis) => {
        const input = dimensionInputsByCartonId.get(issue.carton.carton_id)?.[axis];
        input?.classList?.add('is-invalid');
        input?.setAttribute?.('aria-invalid', 'true');
      }));
      const go = await dialog.confirm({
        title: 'Complete carton dimensions',
        message: 'Every carton needs complete, saved dimensions before image review can be completed. Your current entries are preserved as drafts.',
        details: dimensionIssues.map(({ index, axes, dirty }) => `${image.original_filename || 'Cargo image'} · Carton ${index + 1}: ${dirty ? 'save the changes' : `complete ${axes.join(', ')}`}`),
        confirmLabel: 'Go to dimensions',
        cancelLabel: 'Close',
        tone: 'warning',
      });
      if (go) await goToDimensionIssue(firstIncompleteDimension);
      return;
    }

    const unsavedReview = cartons.find((carton) => unsavedDrafts.has(carton.carton_id)
      || (carton.carton_id === selectedCartonId && formIsDirty(carton)));
    if (unsavedReview) {
      const index = cartons.findIndex((carton) => carton.carton_id === unsavedReview.carton_id);
      const go = await dialog.confirm({
        title: 'Save carton edits first',
        message: 'Save or discard carton class and image-box edits before completing review.',
        details: [`${image.original_filename || 'Cargo image'} · Carton ${index + 1}`],
        confirmLabel: 'Go to carton',
        cancelLabel: 'Close',
        tone: 'warning',
      });
      if (go) {
        selectCarton(unsavedReview.carton_id);
        selectedPanel.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
      }
      return;
    }

    if (imageReviewComplete(cartons)) {
      setImageActionMessage(image.image_id, 'Image Review Complete', 'success');
      return;
    }

    const tasks = [];
    cartons.forEach((carton, index) => {
      if (carton.review_status !== 'verified') tasks.push({ carton, index, kind: 'review', suffix: 'verify' });
      if (carton.dimensions?.verification_status !== 'verified') tasks.push({ carton, index, kind: 'dimensions', suffix: 'dimensions/verify' });
    });
    mutationInProgress = true;
    reviewingImageId = image.image_id;
    setMutationBusy(true);
    setImageActionMessage(image.image_id, `Reviewing ${cartons.length} carton${cartons.length === 1 ? '' : 's'}…`);
    const failures = [];
    let succeeded = 0;
    try {
      for (const task of tasks) {
        const path = `/api/v1/inventory/sessions/${encodeURIComponent(inventoryId)}/cartons/${encodeURIComponent(task.carton.carton_id)}/${task.suffix}`;
        try {
          const response = await fetch(`${API_BASE_URL}${path}`, { method: 'POST', headers: { Accept: 'application/json' } });
          const payload = await readResponse(response);
          if (!response.ok) throw mutationError(response, payload, 'Could not complete this carton verification.');
          applySuccessfulMutation(payload);
          succeeded += 1;
        } catch (error) {
          failures.push(`Carton ${task.index + 1}: ${task.kind === 'review' ? 'carton review' : 'dimension verification'} ${error instanceof TypeError ? 'could not be confirmed' : 'failed'}.`);
        }
      }
      const refreshed = await fetchSession({ preferredCartonId: selectedCartonId });
      const refreshedCartons = refreshed ? cartonsForImage(image) : [];
      const complete = refreshed && imageReviewComplete(refreshedCartons);
      if (!refreshed) {
        failures.push('The inventory session could not be refreshed. Refresh before relying on displayed status.');
      }
      if (complete && failures.length === 0) {
        setImageActionMessage(image.image_id, 'Image Review Complete', 'success');
      } else {
        if (!failures.length) failures.push(`${succeeded} verification operation${succeeded === 1 ? '' : 's'} completed, but some cartons still need review.`);
        setImageActionMessage(image.image_id, failures.join(' '), 'warning');
        await dialog.alert({
          title: 'Image review is not complete',
          message: 'Some verification steps did not complete. Successful results have been retained; retry to process the remaining cartons.',
          details: failures,
          confirmLabel: 'Close',
          tone: 'warning',
        });
      }
    } finally {
      reviewingImageId = null;
      setMutationBusy(false);
    }
  }

  function hasAnyDimensionDraft() {
    return dimensionDrafts.size > 0;
  }

  function validateDimensionSet(values) {
    const parsed = {};
    for (const axis of ['length', 'width', 'height']) {
      const raw = String(values?.[axis] ?? '').trim();
      if (!raw) return { ok: false, message: `Enter ${axis} in centimetres.` };
      const value = Number(raw);
      if (!Number.isFinite(value) || value <= 0 || value > 1000) {
        return { ok: false, message: `${axis} must be a finite value greater than 0 and no greater than 1000 cm.` };
      }
      parsed[axis] = value;
    }
    return { ok: true, value: parsed };
  }

  function collectDimensionEdits() {
    const edits = [];
    const errors = [];
    for (const image of getImages()) {
      cartonsForImage(image).forEach((carton, index) => {
        const values = dimensionValuesFor(carton);
        const validated = validateDimensionSet(values);
        if (!validated.ok) {
          const invalidAxes = ['length', 'width', 'height'].filter((axis) => {
            const raw = String(values[axis] ?? '').trim();
            const value = Number(raw);
            return !raw || !Number.isFinite(value) || value <= 0 || value > MAX_DIMENSION_CM;
          });
          const issue = { image, carton, index, axes: invalidAxes };
          errors.push(issue);
          if (!firstIncompleteDimension) firstIncompleteDimension = issue;
          return;
        }
        if (!dimensionDraftIsDirty(carton, values)) return;
        const existing = carton.dimensions;
        if (!existing) {
          edits.push({ image, carton, index, method: 'PUT', body: { ...validated.value, unit: 'cm' } });
          return;
        }
        const body = {};
        for (const axis of ['length', 'width', 'height']) {
          if (Number(existing[axis]) !== validated.value[axis]) body[axis] = validated.value[axis];
        }
        if (Object.keys(body).length) edits.push({ image, carton, index, method: 'PATCH', body });
      });
    }
    return { edits, errors };
  }

  function focusFirstIncompleteDimension() {
    const issue = firstIncompleteDimension;
    if (!issue) return;
    const input = dimensionInputsByCartonId.get(issue.carton.carton_id)?.[issue.axes[0]];
    input?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
    input?.focus?.();
  }

  async function showDimensionValidationDialog(errors) {
    const go = await dialog.confirm({
      title: 'Complete carton dimensions',
      message: 'Some carton dimensions are missing or invalid. Your entered values are preserved as drafts.',
      details: errors.map(({ image, index, axes }) => `${image.original_filename || 'Cargo image'} · Carton ${index + 1}: ${axes.join(', ')}`),
      confirmLabel: 'Go to dimensions',
      cancelLabel: 'Close',
      tone: 'warning',
    });
    if (go) focusFirstIncompleteDimension();
  }

  async function saveAllDimensions() {
    if (dimensionSaveInProgress || mutationInProgress || isReadOnly()) return;
    firstIncompleteDimension = null;
    const { edits, errors } = collectDimensionEdits();
    if (!edits.length) {
      if (errors.length) {
        await showDimensionValidationDialog(errors);
        clearFeedback(dimensionsFeedback);
        return;
      }
      setFeedback(dimensionsFeedback, 'There are no unsaved dimension changes.', 'info');
      return;
    }

    dimensionSaveInProgress = true;
    saveAllDimensionsButton.disabled = true;
    saveAllDimensionsButton.textContent = 'Saving dimensions…';
    refreshSessionButton.disabled = true;
    renderImageGallery();
    const failures = [];
    let savedCount = 0;
    const savedImageIds = new Set();
    try {
      for (const edit of edits) {
        const path = `/api/v1/inventory/sessions/${encodeURIComponent(inventoryId)}/cartons/${encodeURIComponent(edit.carton.carton_id)}/dimensions`;
        try {
          const response = await fetch(`${API_BASE_URL}${path}`, {
            method: edit.method,
            headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
            body: JSON.stringify(edit.body),
          });
          const payload = await readResponse(response);
          if (!response.ok) throw mutationError(response, payload, 'Could not save dimensions.');
          applySuccessfulMutation(payload);
          dimensionDrafts.delete(edit.carton.carton_id);
          savedImageIds.add(edit.image.image_id);
          savedCount += 1;
        } catch (error) {
          failures.push(`${edit.image.original_filename || 'Source image'} · Carton ${edit.index + 1} (${edit.carton.carton_id}): ${error instanceof TypeError ? 'The save result could not be confirmed; refresh before retrying.' : error.message}`);
        }
      }
      persistDimensionDrafts();
      const refreshed = await fetchSession({ preferredCartonId: selectedCartonId });
      if (refreshed) {
        savedImageIds.forEach((imageId) => setImageActionMessage(imageId, 'Dimensions saved. Complete image review again.', 'warning'));
      }
      if (failures.length) {
        const refreshNote = refreshed ? '' : '\nThe backend accepted some saves, but the inventory refresh also failed. Refresh before continuing.';
        setFeedback(dimensionsFeedback, `${savedCount} carton dimension set${savedCount === 1 ? '' : 's'} saved. Unsuccessful values remain as drafts:\n${failures.join('\n')}${refreshNote}`, 'error');
        await dialog.alert({
          title: savedCount ? 'Some dimensions were saved' : 'Dimensions were not saved',
          message: savedCount
            ? 'Successful saves were retained. Failed values remain as drafts; review the details and retry.'
            : 'No failed dimension values were discarded. Review the details and retry.',
          details: failures,
          confirmLabel: 'Close', tone: 'warning',
        });
      } else if (!refreshed) {
        setFeedback(dimensionsFeedback, `${savedCount} carton dimension set${savedCount === 1 ? '' : 's'} saved, but the session could not be refreshed. Refresh before continuing.`, 'warning');
      } else {
        setFeedback(dimensionsFeedback, `${savedCount} carton dimension set${savedCount === 1 ? '' : 's'} saved. Complete image review again to verify the updated dimensions.`, 'success');
      }
    } finally {
      dimensionSaveInProgress = false;
      saveAllDimensionsButton.textContent = 'Save Dimensions';
      refreshSessionButton.disabled = false;
      renderImageGallery();
      updateEditControls();
    }
    if (errors.length) await showDimensionValidationDialog(errors);
  }

  function renderCartons() {
    cartonList.replaceChildren();
    const cartons = getCartons();
    cartonsCount.textContent = `${cartons.length} ${cartons.length === 1 ? 'carton' : 'cartons'}`;
    cartonEmpty.hidden = cartons.length !== 0;
    cartons.forEach((carton, index) => {
      const selected = carton.carton_id === selectedCartonId;
      const card = createElement('button', `carton-card${selected ? ' is-selected' : ''}`);
      card.type = 'button';
      card.setAttribute('aria-pressed', String(selected));
      card.setAttribute('aria-label', `Select carton ${index + 1}, ${carton.class_name || 'Unlabelled carton'}`);
      card.disabled = mutationInProgress;
      card.addEventListener('click', () => selectCarton(carton.carton_id));

      const heading = createElement('div', 'carton-card-heading');
      const identity = createElement('div');
      const className = typeof carton.class_name === 'string' && carton.class_name.trim()
        ? carton.class_name
        : 'Unlabelled carton';
      identity.append(
        createElement('h3', '', `Carton ${index + 1} · ${className}`),
        createElement('p', 'carton-id', typeof carton.carton_id === 'string' ? carton.carton_id : 'Carton ID unavailable'),
      );
      const verified = carton.review_status === 'verified';
      const badge = createElement('span', 'review-badge', verified ? 'Review verified' : 'Review pending');
      badge.dataset.status = verified ? 'verified' : 'pending';
      heading.append(identity, badge);
      card.append(heading);

      const details = createElement('dl', 'carton-details');
      addDetail(details, 'Record type', carton.source === 'manual' ? 'Manually added' : 'YOLO detection');
      addDetail(details, 'YOLO confidence', Number.isFinite(carton.confidence) ? `${(carton.confidence * 100).toFixed(1)}%` : 'Not available');
      addDetail(details, 'Bounding box', boundingBoxText(carton.bounding_box));
      if (carton.dimensions && typeof carton.dimensions === 'object') {
        const dims = carton.dimensions;
        const dimensionText = ['length', 'width', 'height'].every((axis) => Number.isFinite(dims[axis]))
          ? `${dims.length} × ${dims.width} × ${dims.height} ${dims.unit === 'cm' ? 'cm' : ''}`.trim()
          : 'Incomplete';
        addDetail(details, 'Dimensions', dimensionText);
        addDetail(details, 'Dimension verification', dims.verification_status === 'verified' ? 'Verified' : 'Pending');
      } else {
        addDetail(details, 'Dimensions', 'Not entered');
      }
      card.append(details);
      cartonList.append(card);
    });
    renderSelectedCarton();
  }

  function getSavedFormValues(carton) {
    const draft = unsavedDrafts.get(carton.carton_id);
    if (draft) return draft;
    const box = carton.bounding_box || {};
    return {
      className: carton.class_name || '',
      x1: box.x1 === undefined ? '' : String(box.x1),
      y1: box.y1 === undefined ? '' : String(box.y1),
      x2: box.x2 === undefined ? '' : String(box.x2),
      y2: box.y2 === undefined ? '' : String(box.y2),
    };
  }

  function formValues() {
    return {
      className: cartonClassInput.value,
      x1: bboxInputs.x1.value,
      y1: bboxInputs.y1.value,
      x2: bboxInputs.x2.value,
      y2: bboxInputs.y2.value,
    };
  }

  function formIsDirty(carton, values = formValues()) {
    const box = carton.bounding_box || {};
    const original = {
      className: carton.class_name || '',
      x1: box.x1 === undefined ? '' : String(box.x1),
      y1: box.y1 === undefined ? '' : String(box.y1),
      x2: box.x2 === undefined ? '' : String(box.x2),
      y2: box.y2 === undefined ? '' : String(box.y2),
    };
    return Object.keys(original).some((key) => values[key] !== original[key]);
  }

  function updateDraftFromForm() {
    const carton = getSelectedCarton();
    if (!carton) return;
    const values = formValues();
    if (formIsDirty(carton, values)) unsavedDrafts.set(carton.carton_id, values);
    else unsavedDrafts.delete(carton.carton_id);
    draftNote.hidden = !unsavedDrafts.has(carton.carton_id);
    const sourceImage = getImages().find((image) => image.image_id === carton.source_image_id)
      || getImages().find((image) => image.image_id === session?.primary_image_id);
    if (unsavedDrafts.has(carton.carton_id)) showImageNeedsRecompletion(sourceImage?.image_id);
    else if (sourceImage && imageReviewComplete(cartonsForImage(sourceImage))) clearImageActionMessage(sourceImage.image_id);
    if (sourceImage) updateImageReviewPresentation(sourceImage);
    updateEditControls();
    updateConfirmationControls();
  }

  function updateEditControls() {
    const carton = getSelectedCarton();
    const dirty = carton ? formIsDirty(carton) : false;
    const locked = isReadOnly() || mutationInProgress || !carton;
    saveEditButton.disabled = locked || !dirty;
    resetEditButton.disabled = locked || !unsavedDrafts.has(carton?.carton_id);
    verifyButton.disabled = locked || dirty || carton?.review_status === 'verified';
    removeButton.disabled = locked;
    addToggle.disabled = isReadOnly() || mutationInProgress;
    addSubmit.disabled = isReadOnly() || mutationInProgress;
    addClassInput.disabled = isReadOnly() || mutationInProgress;
    Object.values(addBboxInputs).forEach((input) => { input.disabled = isReadOnly() || mutationInProgress; });
    cartonClassInput.disabled = locked;
    Object.values(bboxInputs).forEach((input) => { input.disabled = locked; });
    if (isReadOnly()) setFeedback(editFeedback, 'Editing is unavailable until the inventory session is loaded.', 'info');
  }

  function renderSelectedCarton() {
    const carton = getSelectedCarton();
    selectedPanel.hidden = !carton;
    if (!carton) {
      renderBoundingBoxes();
      return;
    }
    selectedId.textContent = carton.carton_id;
    const verified = carton.review_status === 'verified';
    selectedReviewStatus.textContent = verified ? 'Review verified' : 'Review pending';
    selectedReviewStatus.dataset.status = verified ? 'verified' : 'pending';
    selectedSource.textContent = carton.source === 'manual' ? 'Manually added' : 'YOLO detection';
    selectedConfidence.textContent = Number.isFinite(carton.confidence)
      ? `${(carton.confidence * 100).toFixed(1)}%`
      : 'Not available — manual carton';
    selectedCurrentBox.textContent = boundingBoxText(carton.bounding_box);
    selectedOriginalBox.textContent = carton.original_detection?.bounding_box
      ? boundingBoxText(carton.original_detection.bounding_box)
      : carton.source === 'manual' ? 'No original YOLO box' : 'Not available';

    const values = getSavedFormValues(carton);
    cartonClassInput.value = values.className;
    Object.entries(bboxInputs).forEach(([key, input]) => { input.value = values[key]; });
    draftNote.hidden = !unsavedDrafts.has(carton.carton_id);
    clearFeedback(editFeedback);
    updateEditControls();
    renderBoundingBoxes();
  }

  function captureCurrentDraft() {
    const carton = getSelectedCarton();
    if (!carton) return;
    const values = formValues();
    if (formIsDirty(carton, values)) unsavedDrafts.set(carton.carton_id, values);
    else unsavedDrafts.delete(carton.carton_id);
  }

  function selectCarton(cartonId) {
    if (mutationInProgress || cartonId === selectedCartonId) return;
    captureCurrentDraft();
    selectedCartonId = cartonId;
    renderCartons();
  }

  function parseBoundingBox(values, imageWidth, imageHeight, { optional = false, source = 'manual' } = {}) {
    const raw = [values.x1, values.y1, values.x2, values.y2].map((value) => String(value ?? '').trim());
    const emptyCount = raw.filter((value) => value === '').length;
    if (emptyCount === 4) {
      if (optional) return { ok: true, value: undefined };
      if (source === 'manual') return { ok: true, value: null };
      return { ok: false, message: 'A YOLO carton must keep a bounding box.' };
    }
    if (emptyCount !== 0) return { ok: false, message: 'Enter all four bounding-box coordinates or leave all four blank.' };
    const [x1, y1, x2, y2] = raw.map(Number);
    const box = { x1, y1, x2, y2 };
    if (!Object.values(box).every(Number.isFinite)) return { ok: false, message: 'Bounding-box coordinates must be finite numbers.' };
    if (x1 < 0 || y1 < 0 || x2 > imageWidth || y2 > imageHeight || x1 >= x2 || y1 >= y2) {
      return { ok: false, message: `Bounding box must satisfy 0 ≤ x1 < x2 ≤ ${imageWidth} and 0 ≤ y1 < y2 ≤ ${imageHeight} pixels.` };
    }
    return { ok: true, value: box };
  }

  async function readResponse(response) {
    try { return await response.json(); } catch (_) { return null; }
  }

  function apiErrorMessage(response, payload, fallback) {
    if (typeof payload?.detail === 'string') return `${fallback} ${payload.detail}`;
    if (response.status === 404) return 'Inventory or carton not found. Refresh the session and try again.';
    if (response.status === 409) return 'This inventory cannot be changed in its current state.';
    if (response.status === 422) return 'The carton data was not valid. Check the class and image-coordinate bounding box.';
    if (response.status === 503) return 'The inventory service is unavailable. Check the backend and retry.';
    return `${fallback} The service returned HTTP ${response.status}.`;
  }

  function mutationError(response, payload, fallback) {
    const error = new Error(apiErrorMessage(response, payload, fallback));
    error.status = response.status;
    return error;
  }

  function validateSession(value) {
    return value && typeof value === 'object'
      && typeof value.inventory_id === 'string'
      && value.inventory_id.toLowerCase() === inventoryId.toLowerCase()
      && ['draft', 'confirmed'].includes(value.status)
      && Array.isArray(value.cartons)
      && value.cartons.every((carton) => carton && typeof carton.carton_id === 'string');
  }

  async function loadSourceImages() {
    const images = getImages();
    const validImageIds = new Set(images.map((image) => image.image_id));
    for (const [imageId, objectUrl] of imageUrls) {
      if (!validImageIds.has(imageId)) {
        URL.revokeObjectURL(objectUrl);
        imageUrls.delete(imageId);
        imageRecordsById.delete(imageId);
      }
    }
    const imageStore = window.SmartCargoImageStore;
    let unavailableCount = 0;
    for (const image of images) {
      imageRecordsById.set(image.image_id, image);
      if (imageUrls.has(image.image_id)) continue;
      try {
        if (!imageStore || typeof imageStore.get !== 'function') throw new Error('Image store unavailable');
        let record = await imageStore.get(inventoryId, image.image_id);
        // A legacy v1 image can be associated safely only with a session that
        // exposes its single primary image ID.
        if (!record && image.image_id === session.primary_image_id && images.length === 1) {
          record = await imageStore.get(inventoryId);
        }
        if (!record || !(record.blob instanceof Blob)) throw new Error('Original image missing');
        imageUrls.set(image.image_id, URL.createObjectURL(record.blob));
      } catch (_) {
        unavailableCount += 1;
      }
    }
    imageUnavailable.hidden = images.length > 0 && unavailableCount === 0;
    imageUnavailable.textContent = images.length === 0
      ? 'No source image metadata is available for this inventory.'
      : unavailableCount
        ? `${unavailableCount} original image${unavailableCount === 1 ? ' is' : 's are'} unavailable in this browser. Carton records and dimensions remain available.`
        : '';
    renderImageGallery();
  }

  async function fetchSession({ preferredCartonId = selectedCartonId, initial = false } = {}) {
    if (isLoading) return false;
    isLoading = true;
    if (initial) displayState('loading');
    retryButton.disabled = true;
    refreshSessionButton.disabled = true;
    try {
      const response = await fetch(`${API_BASE_URL}/api/v1/inventory/sessions/${encodeURIComponent(inventoryId)}`, {
        method: 'GET', headers: { Accept: 'application/json' },
      });
      const payload = await readResponse(response);
      if (response.status === 404) {
        displayState('not-found');
        return false;
      }
      if (!response.ok) throw new Error(apiErrorMessage(response, payload, 'Could not load the inventory.'));
      if (!validateSession(payload)) throw new Error('The inventory service returned an unexpected session response.');

      session = payload;
      const liveCartonIds = new Set(session.cartons.map((carton) => carton.carton_id));
      let removedStaleDraft = false;
      for (const cartonId of dimensionDrafts.keys()) {
        if (!liveCartonIds.has(cartonId)) {
          dimensionDrafts.delete(cartonId);
          removedStaleDraft = true;
        }
      }
      if (removedStaleDraft) persistDimensionDrafts();
      sessionIdField.textContent = session.inventory_id;
      sessionStatus.textContent = session.status;
      sessionStatus.dataset.status = session.status;
      cartonCountField.textContent = Number.isInteger(session.carton_count) ? String(session.carton_count) : String(session.cartons.length);
      const images = getImages();
      imageCountField.textContent = String(Number.isInteger(session.image_count) ? session.image_count : images.length);
      updateConfirmationControls();
      const selectedStillExists = session.cartons.some((carton) => carton.carton_id === preferredCartonId);
      selectedCartonId = selectedStillExists ? preferredCartonId : (session.cartons[0]?.carton_id || null);
      renderCartons();
      displayState('ready');
      await loadSourceImages();
      renderCartons();
      return true;
    } catch (error) {
      if (session && !initial) {
        setFeedback(sessionRefreshStatus, 'Could not refresh the inventory. The last confirmed backend response is still displayed; retry before relying on its current status.', 'error');
        displayState('ready');
      } else {
        errorMessage.textContent = error instanceof TypeError
          ? 'Could not reach the SmartCargo AI service at http://127.0.0.1:8000. Check the backend and retry.'
          : (error instanceof Error ? error.message : 'The inventory could not be loaded. Retry the request.');
        displayState('error');
      }
      return false;
    } finally {
      isLoading = false;
      retryButton.disabled = false;
      refreshSessionButton.disabled = mutationInProgress;
      updateConfirmationControls();
    }
  }

  function setMutationBusy(active) {
    mutationInProgress = active;
    refreshSessionButton.disabled = active || isLoading;
    saveAllDimensionsButton.disabled = active || isReadOnly() || !hasAnyDimensionDraft();
    addToggle.disabled = active || isReadOnly();
    addSubmit.disabled = active || isReadOnly();
    addCancel.disabled = active;
    addClassInput.disabled = active || isReadOnly();
    Object.values(addBboxInputs).forEach((input) => { input.disabled = active || isReadOnly(); });
    cartonClassInput.disabled = active || isReadOnly();
    Object.values(bboxInputs).forEach((input) => { input.disabled = active || isReadOnly(); });
    saveEditButton.disabled = active || isReadOnly() || !getSelectedCarton() || !formIsDirty(getSelectedCarton());
    resetEditButton.disabled = active || isReadOnly() || !unsavedDrafts.has(selectedCartonId);
    verifyButton.disabled = active || isReadOnly() || !getSelectedCarton() || getSelectedCarton()?.review_status === 'verified' || formIsDirty(getSelectedCarton());
    removeButton.disabled = active || isReadOnly() || !getSelectedCarton();
    cartonList.querySelectorAll?.('button').forEach((button) => { button.disabled = active; });
    renderImageGallery();
    updateConfirmationControls();
  }

  async function refreshAfterMutation(preferredId, messageElement, successText, mutationPayload = null) {
    applySuccessfulMutation(mutationPayload);
    const refreshed = await fetchSession({ preferredCartonId: preferredId });
    if (refreshed) setFeedback(messageElement, successText, 'success');
    else setFeedback(messageElement, `${successText} The backend accepted the change, but refresh failed. The inventory is shown as editable; refresh before continuing.`, 'warning');
    return refreshed;
  }

  function applySuccessfulMutation(payload) {
    const candidate = validateSession(payload) ? payload
      : validateSession(payload?.inventory) ? payload.inventory : null;
    if (candidate) {
      session = candidate;
    } else if (payload && typeof payload.carton_id === 'string') {
      const index = getCartons().findIndex((carton) => carton.carton_id === payload.carton_id);
      if (index >= 0) {
        const cartons = [...session.cartons];
        cartons[index] = { ...cartons[index], ...payload };
        session = { ...session, cartons };
      }
    }
    // A successful packing-relevant API response is the backend's confirmation
    // that the mutation committed. If its response omits the session, hide the
    // old handoff while the authoritative GET refresh is in progress.
    if (session?.status === 'confirmed') {
      session = {
        ...session,
        status: 'draft',
        confirmed_revision: null,
        revision: Number.isInteger(session.revision) ? session.revision + 1 : session.revision,
      };
    }
    if (!session) return;
    sessionStatus.textContent = session.status;
    sessionStatus.dataset.status = session.status;
    cartonCountField.textContent = Number.isInteger(session.carton_count) ? String(session.carton_count) : String(session.cartons.length);
    const images = getImages();
    imageCountField.textContent = String(Number.isInteger(session.image_count) ? session.image_count : images.length);
    updateConfirmationControls();
    renderImageGallery();
  }

  async function handleMutationFailure(messageElement, error, fallback) {
    let message;
    if (error instanceof TypeError) {
      message = 'The request response was lost. Refresh the inventory before retrying to check whether the change was applied.';
    } else {
      message = error instanceof Error ? error.message : fallback;
    }
    if (error?.status === 409) await fetchSession();
    setFeedback(messageElement, message, 'error');
    await dialog.alert({
      title: error?.status === 409 ? 'Inventory changed' : 'Change not completed',
      message: `${message} Your unsaved entries have been kept.`,
      confirmLabel: 'Close',
      tone: 'warning',
    });
  }

  async function submitCartonEdit(event) {
    event.preventDefault();
    const carton = getSelectedCarton();
    if (!carton || mutationInProgress || isReadOnly()) return;
    const className = cartonClassInput.value.trim();
    if (!className || className.length > 80) {
      setFeedback(editFeedback, 'Carton class must contain 1–80 characters.', 'error');
      return;
    }
    const values = formValues();
    const parsedBox = parseBoundingBox(values, session.image_width, session.image_height, { source: carton.source });
    if (!parsedBox.ok) {
      setFeedback(editFeedback, parsedBox.message, 'error');
      return;
    }
    const body = {};
    if (className !== carton.class_name) body.class_name = className;
    const currentBox = carton.bounding_box;
    const boxChanged = (parsedBox.value === null && currentBox !== null)
      || (parsedBox.value && (!currentBox || ['x1', 'y1', 'x2', 'y2'].some((key) => parsedBox.value[key] !== currentBox[key])));
    if (boxChanged) body.bounding_box = parsedBox.value;
    if (!Object.keys(body).length) {
      unsavedDrafts.delete(carton.carton_id);
      renderSelectedCarton();
      return;
    }

    clearFeedback(editFeedback);
    setMutationBusy(true);
    setFeedback(editFeedback, 'Saving carton changes…');
    try {
      const response = await fetch(`${API_BASE_URL}/api/v1/inventory/sessions/${encodeURIComponent(inventoryId)}/cartons/${encodeURIComponent(carton.carton_id)}`, {
        method: 'PATCH',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const payload = await readResponse(response);
      if (!response.ok) throw mutationError(response, payload, 'Could not update this carton.');
      unsavedDrafts.delete(carton.carton_id);
      const refreshed = await refreshAfterMutation(carton.carton_id, editFeedback, 'Carton updated. Review status is pending until you complete image review again.', payload);
      const sourceImage = getImages().find((image) => image.image_id === carton.source_image_id)
        || getImages().find((image) => image.image_id === session?.primary_image_id);
      if (refreshed && sourceImage) setImageActionMessage(sourceImage.image_id, 'Carton changes saved. Complete image review again.', 'warning');
    } catch (error) {
      await handleMutationFailure(editFeedback, error, 'Could not update this carton.');
    } finally {
      setMutationBusy(false);
      updateEditControls();
    }
  }

  function validateAddCarton() {
    const className = addClassInput.value.trim();
    if (!className || className.length > 80) return { ok: false, message: 'Carton class must contain 1–80 characters.' };
    const raw = Object.fromEntries(Object.entries(addBboxInputs).map(([key, input]) => [key, input.value.trim()]));
    const empty = Object.values(raw).filter((value) => value === '').length;
    if (empty === 4) return { ok: true, body: { class_name: className } };
    const box = parseBoundingBox(raw, session.image_width, session.image_height, { optional: true });
    if (!box.ok) return box;
    return { ok: true, body: { class_name: className, bounding_box: box.value } };
  }

  async function submitAddCarton(event) {
    event.preventDefault();
    if (mutationInProgress || isReadOnly()) return;
    const validated = validateAddCarton();
    if (!validated.ok) {
      setFeedback(addFeedback, validated.message, 'error');
      return;
    }
    const oldIds = new Set(getCartons().map((carton) => carton.carton_id));
    clearFeedback(addFeedback);
    setMutationBusy(true);
    setFeedback(addFeedback, 'Adding manual carton…');
    try {
      const response = await fetch(`${API_BASE_URL}/api/v1/inventory/sessions/${encodeURIComponent(inventoryId)}/cartons`, {
        method: 'POST',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify(validated.body),
      });
      const payload = await readResponse(response);
      if (!response.ok) throw mutationError(response, payload, 'Could not add the carton.');
      const newCarton = Array.isArray(payload?.cartons)
        ? payload.cartons.find((item) => !oldIds.has(item.carton_id))
        : null;
      addForm.reset();
      addClassInput.value = 'Carton';
      Object.values(addBboxInputs).forEach((input) => { input.value = ''; });
      addForm.hidden = true;
      await refreshAfterMutation(newCarton?.carton_id || selectedCartonId, addFeedback, 'Carton added as a manual record. It has no YOLO confidence and needs review verification.', payload);
    } catch (error) {
      await handleMutationFailure(addFeedback, error, 'Could not add the carton. Refresh the session before retrying if the connection was interrupted.');
    } finally {
      setMutationBusy(false);
      updateEditControls();
    }
  }

  async function verifyCartonReview(carton, feedbackElement = dimensionsFeedback) {
    if (!carton || mutationInProgress || dimensionSaveInProgress || isReadOnly()) return;
    if (unsavedDrafts.has(carton.carton_id) || (carton.carton_id === selectedCartonId && formIsDirty(carton))) {
      setFeedback(feedbackElement, 'Save or discard the carton edits before review verification.', 'error');
      return;
    }
    setMutationBusy(true);
    setFeedback(feedbackElement, 'Verifying carton review…');
    try {
      const response = await fetch(`${API_BASE_URL}/api/v1/inventory/sessions/${encodeURIComponent(inventoryId)}/cartons/${encodeURIComponent(carton.carton_id)}/verify`, {
        method: 'POST', headers: { Accept: 'application/json' },
      });
      const payload = await readResponse(response);
      if (!response.ok) throw mutationError(response, payload, 'Could not verify this carton.');
      await refreshAfterMutation(carton.carton_id, feedbackElement, 'Carton review verified. Dimension verification remains a separate step.', payload);
    } catch (error) {
      await handleMutationFailure(feedbackElement, error, 'Could not verify this carton.');
    } finally {
      setMutationBusy(false);
      updateEditControls();
    }
  }

  async function verifySelectedCarton() {
    const carton = getSelectedCarton();
    if (!carton) return;
    if (formIsDirty(carton)) {
      setFeedback(editFeedback, 'Save or discard the unsaved carton edits before verification.', 'error');
      return;
    }
    await verifyCartonReview(carton, editFeedback);
  }

  async function removeSelectedCarton() {
    const carton = getSelectedCarton();
    if (!carton || mutationInProgress || isReadOnly()) return;
    const hasDraft = unsavedDrafts.has(carton.carton_id) || dimensionDrafts.has(carton.carton_id);
    const confirmed = await dialog.confirm({
      title: 'Delete this carton?',
      message: `Delete ${carton.class_name || 'this carton'} from the inventory?${hasDraft ? ' Its unsaved edits will be discarded.' : ''}`,
      confirmLabel: 'Delete Carton',
      cancelLabel: 'Keep Carton',
      tone: 'danger',
    });
    if (!confirmed) return;
    const currentIndex = getCartons().findIndex((item) => item.carton_id === carton.carton_id);
    const nextCarton = getCartons()[currentIndex + 1] || getCartons()[currentIndex - 1] || null;
    setMutationBusy(true);
    setFeedback(editFeedback, 'Removing carton…');
    try {
      const response = await fetch(`${API_BASE_URL}/api/v1/inventory/sessions/${encodeURIComponent(inventoryId)}/cartons/${encodeURIComponent(carton.carton_id)}`, {
        method: 'DELETE', headers: { Accept: 'application/json' },
      });
      const payload = response.status === 204 ? null : await readResponse(response);
      if (!response.ok) throw mutationError(response, payload, 'Could not remove this carton.');
      unsavedDrafts.delete(carton.carton_id);
      dimensionDrafts.delete(carton.carton_id);
      persistDimensionDrafts();
      await refreshAfterMutation(nextCarton?.carton_id || null, editFeedback, 'Carton removed from the inventory.', payload);
    } catch (error) {
      await handleMutationFailure(editFeedback, error, 'Could not remove this carton.');
    } finally {
      setMutationBusy(false);
      updateEditControls();
    }
  }

  function toggleAddForm(show) {
    if (mutationInProgress || isReadOnly()) return;
    addForm.hidden = !show;
    if (show) addClassInput.focus();
    else clearFeedback(addFeedback);
  }

  Object.values(bboxInputs).forEach((input) => input.addEventListener('input', updateDraftFromForm));
  cartonClassInput.addEventListener('input', updateDraftFromForm);
  editForm.addEventListener('submit', submitCartonEdit);
  resetEditButton.addEventListener('click', () => {
    if (selectedCartonId) unsavedDrafts.delete(selectedCartonId);
    renderSelectedCarton();
  });
  verifyButton.addEventListener('click', verifySelectedCarton);
  removeButton.addEventListener('click', removeSelectedCarton);
  addToggle.addEventListener('click', () => toggleAddForm(addForm.hidden));
  addCancel.addEventListener('click', () => toggleAddForm(false));
  addForm.addEventListener('submit', submitAddCarton);
  retryButton.addEventListener('click', () => fetchSession({ initial: true }));
  refreshSessionButton.addEventListener('click', async () => {
    captureCurrentDraft();
    sessionRefreshStatus.textContent = 'Refreshing inventory from the backend…';
    sessionRefreshStatus.hidden = false;
    const refreshed = await fetchSession();
    if (refreshed) sessionRefreshStatus.textContent = 'Inventory session refreshed. Unsaved edits remain in this page until saved or discarded.';
  });
  showOtherBoxes.addEventListener('change', () => {
    showAllBoundingBoxes = showOtherBoxes.checked;
    renderBoundingBoxes();
  });
  saveAllDimensionsButton.addEventListener('click', saveAllDimensions);
  confirmInventoryButton.addEventListener('click', confirmInventory);
  lightboxClose.addEventListener('click', closeLightbox);
  imageLightbox.addEventListener('click', (event) => {
    if (event.target !== lightboxImage && event.target !== lightboxClose) closeLightbox();
  });
  window.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !imageLightbox.hidden) closeLightbox();
  });
  window.addEventListener('beforeunload', () => {
    imageUrls.forEach((objectUrl) => URL.revokeObjectURL(objectUrl));
  });

  if (!UUID_PATTERN.test(inventoryId || '')) displayState('invalid');
  else fetchSession({ initial: true });
})();
