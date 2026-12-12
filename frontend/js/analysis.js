(() => {
  const API_BASE_URL = 'http://127.0.0.1:8000';
  const COMBINED_ANALYSIS_PATH = '/api/v1/analysis/combined';
  const BATCH_INVENTORY_PATH = '/api/v1/inventory/sessions/batch';
  const MAX_FILE_SIZE = 10 * 1024 * 1024;
  const MAX_IMAGE_PIXELS = 40_000_000;
  const MAX_IMAGES_PER_INVENTORY = 50;
  const ALLOWED_EXTENSIONS = new Set(['jpg', 'jpeg', 'png', 'webp']);
  const ALLOWED_MIME_TYPES = new Set(['image/jpeg', 'image/jpg', 'image/png', 'image/webp']);
  const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const HTTP_ERROR_MESSAGES = {
    400: 'The uploaded image is empty or could not be decoded. Choose a valid image and retry.',
    413: 'The image exceeds the 10 MiB upload limit or the 40 megapixel image limit.',
    415: 'The service did not accept this image format. Choose a JPEG, PNG, or WEBP image.',
    422: 'The analysis request was not valid. Check the image and retry.',
    502: 'The AI analysis service could not complete the request.',
    503: 'An analysis service is unavailable. Check that the SmartCargo AI backend is running and configured.',
    504: 'Groq Vision timed out while analyzing the image. You can retry.',
  };

  const themeToggle = document.getElementById('theme-toggle');
  const fileInput = document.getElementById('cargo-image-input');
  const dropZone = document.getElementById('drop-zone');
  const browseButton = document.getElementById('browse-files');
  const selectedImages = document.getElementById('selected-images');
  const uploadStatus = document.getElementById('upload-status');
  const analyzeButton = document.getElementById('analyze-cargo');
  const inventoryPanel = document.getElementById('inventory-create-panel');
  const createInventoryButton = document.getElementById('create-inventory');
  const inventoryFeedback = document.getElementById('inventory-feedback');
  const themeKey = 'smartcargo-ai-theme';

  let items = [];
  let nextItemId = 1;
  let isAddingFiles = false;
  let isProcessing = false;
  let isCreatingInventory = false;
  let isSavingImages = false;
  let createdInventory = null;
  let mappedImages = [];
  let creationStatusUnknown = false;
  const savedImageIds = new Set();

  function setTheme(theme) {
    const selected = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.dataset.theme = selected;
    themeToggle.setAttribute('aria-label', `Switch to ${selected === 'light' ? 'dark' : 'light'} theme`);
    themeToggle.setAttribute('aria-pressed', String(selected === 'dark'));
    try { localStorage.setItem(themeKey, selected); } catch (_) { /* Storage may be unavailable in restricted contexts. */ }
  }

  let savedTheme = 'light';
  try { savedTheme = localStorage.getItem(themeKey) || 'light'; } catch (_) { /* Keep the light default. */ }
  setTheme(savedTheme);
  themeToggle.addEventListener('click', () => {
    setTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light');
  });

  function createElement(tagName, className = '', text = '') {
    const element = document.createElement(tagName);
    if (className) element.className = className;
    if (text !== '') element.textContent = String(text);
    return element;
  }

  function setUploadStatus(text, kind = '') {
    uploadStatus.textContent = text;
    if (kind) uploadStatus.dataset.state = kind;
    else delete uploadStatus.dataset.state;
  }

  function formatFileSize(bytes) {
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KiB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
  }

  function validateFile(file) {
    if (!file || typeof file.name !== 'string') return 'Choose an image file to continue.';
    const extension = file.name.split('.').pop()?.toLowerCase() || '';
    if (!ALLOWED_EXTENSIONS.has(extension)) return `${file.name}: unsupported file type. Choose a JPEG, JPG, PNG, or WEBP image.`;
    if (file.type && !ALLOWED_MIME_TYPES.has(file.type.toLowerCase())) return `${file.name}: this file is not recognized as a supported image.`;
    if (!Number.isFinite(file.size) || file.size <= 0) return `${file.name}: the selected file is empty.`;
    if (file.size > MAX_FILE_SIZE) return `${file.name}: the image is larger than the 10 MiB limit.`;
    return '';
  }

  function fileKey(file) {
    return [file.name, file.size, file.lastModified || 0, file.type || ''].join('|');
  }

  function successfulItems() {
    return items.filter((item) => item.status === 'success' && item.yoloResult);
  }

  function canEditFiles() {
    return !isAddingFiles && !isProcessing && !isCreatingInventory && !isSavingImages && !createdInventory && !creationStatusUnknown;
  }

  function updateActions() {
    const editable = canEditFiles();
    fileInput.disabled = !editable;
    browseButton.disabled = !editable;
    const retryable = items.some((item) => item.status === 'queued' || item.status === 'failed');
    analyzeButton.disabled = !editable || !retryable || items.some((item) => item.status === 'validating');
    analyzeButton.textContent = isProcessing ? 'Analyzing images…' : 'Analyze Images';
    analyzeButton.setAttribute('aria-busy', String(isProcessing));

    const hasSuccess = successfulItems().length > 0;
    inventoryPanel.hidden = !hasSuccess && !createdInventory;
    if (creationStatusUnknown) {
      createInventoryButton.textContent = 'Inventory status unknown';
      createInventoryButton.disabled = true;
    } else if (createdInventory && mappedImages.length) {
      const pending = mappedImages.some((entry) => !savedImageIds.has(entry.image.image_id));
      createInventoryButton.textContent = pending ? 'Retry Saving Images & Continue' : 'Opening Inventory…';
      createInventoryButton.disabled = isCreatingInventory || isSavingImages || !pending;
    } else if (!createdInventory) {
      createInventoryButton.textContent = isCreatingInventory ? 'Creating Inventory…' : 'Continue / Create Inventory';
      createInventoryButton.disabled = !hasSuccess || isProcessing || isCreatingInventory || isSavingImages || creationStatusUnknown;
    }
    createInventoryButton.setAttribute('aria-busy', String(isCreatingInventory || isSavingImages));
  }

  function buildGroqSummary(parent, item) {
    const section = createElement('div', 'image-groq-summary');
    section.append(createElement('h4', '', 'Supplementary Groq observations'));
    if (!item.groqResult) {
      section.append(createElement('p', 'image-groq-unavailable', item.groqError || 'Groq observations were unavailable. YOLO detections remain usable for inventory.'));
      parent.append(section);
      return;
    }
    const estimate = item.groqResult.carton_count_estimate;
    const estimateValue = Number.isInteger(estimate?.value) ? estimate.value : 'Not available';
    section.append(createElement('p', 'estimate-note', `AI carton count estimate (unverified): ${estimateValue}. This estimate is not used to create inventory.`));
    const observations = item.groqResult.observations || {};
    if (typeof observations.packaging_condition === 'string' && observations.packaging_condition) {
      section.append(createElement('p', 'image-groq-condition', `Packaging: ${observations.packaging_condition}`));
    }
    const uncertainty = Array.isArray(observations.uncertainties) ? observations.uncertainties : [];
    if (uncertainty.length) section.append(createElement('p', 'image-groq-uncertainty', `Uncertainty: ${uncertainty.map(String).join('; ')}`));
    parent.append(section);
  }

  function drawDetectionOverlay(item, svg) {
    svg.replaceChildren();
    const result = item.yoloResult;
    if (!result || !Array.isArray(result.detections)) return;
    svg.setAttribute('viewBox', `0 0 ${result.image_width} ${result.image_height}`);
    svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
    const markerWidth = Math.max(28, result.image_width * 0.065);
    const markerHeight = Math.max(23, result.image_height * 0.07);
    const strokeWidth = Math.max(2, Math.min(result.image_width, result.image_height) * 0.006);
    result.detections.forEach((detection, index) => {
      const box = detection.bounding_box;
      const group = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      const title = document.createElementNS('http://www.w3.org/2000/svg', 'title');
      const backendCarton = item.cartonRecords?.[index];
      title.textContent = backendCarton
        ? `Carton ${index + 1} · ${backendCarton.carton_id}`
        : `Carton ${index + 1} · ${detection.class_name || 'Carton'}`;
      const rectangle = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
      rectangle.setAttribute('x', box.x1);
      rectangle.setAttribute('y', box.y1);
      rectangle.setAttribute('width', box.x2 - box.x1);
      rectangle.setAttribute('height', box.y2 - box.y1);
      rectangle.setAttribute('class', 'detection-box');
      rectangle.setAttribute('stroke-width', strokeWidth);

      const labelX = Math.min(Math.max(box.x1 + strokeWidth, 0), Math.max(0, result.image_width - markerWidth));
      const labelY = Math.min(Math.max(box.y1 + strokeWidth, 0), Math.max(0, result.image_height - markerHeight));
      const label = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
      label.setAttribute('x', labelX);
      label.setAttribute('y', labelY);
      label.setAttribute('width', markerWidth);
      label.setAttribute('height', markerHeight);
      label.setAttribute('rx', Math.max(3, markerHeight * 0.16));
      label.setAttribute('class', 'detection-number-bg');
      const number = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      number.setAttribute('x', labelX + markerWidth / 2);
      number.setAttribute('y', labelY + markerHeight * 0.72);
      number.setAttribute('text-anchor', 'middle');
      number.setAttribute('class', 'detection-number');
      number.setAttribute('font-size', markerHeight * 0.62);
      number.textContent = String(index + 1);
      group.append(title, rectangle, label, number);
      svg.append(group);
    });
  }

  function renderCard(item) {
    const article = createElement('article', `image-job-card image-job-${item.status}`);
    article.dataset.itemId = item.id;
    const header = createElement('header', 'image-job-header');
    const heading = createElement('div', 'image-job-heading');
    heading.append(
      createElement('h3', 'image-job-name', item.file.name),
      createElement('p', 'image-job-size', formatFileSize(item.file.size)),
    );
    const stateLabels = {
      validating: 'Checking image', queued: 'Ready to analyze', processing: 'Processing',
      success: 'YOLO complete', failed: 'YOLO failed',
    };
    const status = createElement('span', `image-job-status status-${item.status}`, stateLabels[item.status] || 'Ready');
    header.append(heading, status);
    const image = createElement('img', 'image-job-preview');
    image.src = item.previewUrl;
    image.alt = `Cargo image preview: ${item.file.name}`;
    article.append(header, image);

    const footer = createElement('div', 'image-job-footer');
    if (item.status === 'success' && item.yoloResult) {
      const count = Array.isArray(item.yoloResult.detections) ? item.yoloResult.detections.length : 0;
      footer.append(createElement('p', 'image-carton-count', `${count} carton${count === 1 ? '' : 's'} detected`));
    } else if (item.status === 'processing') {
      footer.append(createElement('p', 'image-processing-note', 'YOLO detection and supplementary visual analysis are running for this image.'));
    } else if (item.status === 'failed') {
      footer.append(createElement('p', 'image-job-error', item.error || 'YOLO could not analyze this image. Retry or remove it.'));
      const retry = createElement('button', 'btn btn-outline-secondary image-retry-button', 'Retry this image');
      retry.type = 'button';
      retry.disabled = !canEditFiles();
      retry.addEventListener('click', () => processItems([item]));
      footer.append(retry);
    } else {
      footer.append(createElement('p', 'image-processing-note', item.status === 'validating' ? 'Checking image dimensions…' : 'Ready for independent YOLO and Groq processing.'));
    }

    const actions = createElement('div', 'image-job-actions');
    const remove = createElement('button', 'image-remove-button');
    remove.type = 'button';
    remove.disabled = !canEditFiles();
    remove.setAttribute('aria-label', `Remove ${item.file.name}`);
    remove.setAttribute('title', 'Remove image');
    const trash = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    trash.setAttribute('viewBox', '0 0 24 24');
    trash.setAttribute('aria-hidden', 'true');
    const trashPath = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    trashPath.setAttribute('d', 'M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m3 3v7m6-7v7');
    trash.append(trashPath);
    remove.append(trash);
    remove.addEventListener('click', () => removeItem(item.id));
    actions.append(remove);
    footer.append(actions);
    article.append(footer);
    return article;
  }

  function renderItems() {
    selectedImages.replaceChildren(...items.map(renderCard));
    updateActions();
  }

  function removeItem(itemId) {
    if (!canEditFiles()) return;
    const index = items.findIndex((item) => item.id === itemId);
    if (index < 0) return;
    const [removed] = items.splice(index, 1);
    URL.revokeObjectURL(removed.previewUrl);
    renderItems();
    setUploadStatus(`Removed ${removed.file.name}. Its preview and detection result were removed.`, 'success');
  }

  async function decodeSelectedImage(file) {
    const error = validateFile(file);
    if (error) throw new Error(error);
    const previewUrl = URL.createObjectURL(file);
    return new Promise((resolve, reject) => {
      const image = new Image();
      image.onload = () => {
        if (!image.naturalWidth || !image.naturalHeight) {
          URL.revokeObjectURL(previewUrl);
          reject(new Error(`${file.name}: image dimensions could not be read.`));
          return;
        }
        if (image.naturalWidth * image.naturalHeight > MAX_IMAGE_PIXELS) {
          URL.revokeObjectURL(previewUrl);
          reject(new Error(`${file.name}: image dimensions exceed the 40 megapixel limit.`));
          return;
        }
        resolve({ previewUrl, imageWidth: image.naturalWidth, imageHeight: image.naturalHeight });
      };
      image.onerror = () => {
        URL.revokeObjectURL(previewUrl);
        reject(new Error(`${file.name}: this file could not be decoded as an image.`));
      };
      image.src = previewUrl;
    });
  }

  async function addFiles(fileList) {
    if (!canEditFiles()) return;
    const incoming = Array.from(fileList || []);
    const errors = [];
    let added = 0;
    isAddingFiles = true;
    updateActions();
    try {
      for (const file of incoming) {
        if (items.some((item) => item.fingerprint === fileKey(file))) {
          errors.push(`${file.name}: already selected.`);
          continue;
        }
        if (items.length >= MAX_IMAGES_PER_INVENTORY) {
          errors.push(`You can select at most ${MAX_IMAGES_PER_INVENTORY} images for one inventory.`);
          break;
        }
        try {
          const decoded = await decodeSelectedImage(file);
          items.push({
            id: `selected-image-${nextItemId++}`,
            fingerprint: fileKey(file),
            file,
            ...decoded,
            status: 'queued',
            yoloResult: null,
            groqResult: null,
            groqError: '',
            error: '',
            cartonRecords: null,
          });
          added += 1;
        } catch (error) {
          errors.push(error.message || `${file.name}: image could not be added.`);
        }
      }
    } finally {
      isAddingFiles = false;
      renderItems();
    }
    const message = [
      added ? `${added} image${added === 1 ? '' : 's'} added.` : '',
      errors.join(' '),
    ].filter(Boolean).join(' ');
    setUploadStatus(message || 'Choose cargo images to begin.', errors.length ? 'error' : (added ? 'success' : ''));
  }

  function safeErrorMessage(statusCode, payload) {
    const base = HTTP_ERROR_MESSAGES[statusCode] || `The request failed with HTTP ${statusCode}.`;
    const detail = typeof payload?.detail === 'string' ? payload.detail : '';
    return detail ? `${base} ${detail}` : base;
  }

  function validDetectionResult(result, item) {
    if (!result || typeof result !== 'object' || !Array.isArray(result.detections)
      || !Number.isInteger(result.total_carton_detections)
      || result.total_carton_detections !== result.detections.length
      || result.image_width !== item.imageWidth || result.image_height !== item.imageHeight) return false;
    return result.detections.every((detection) => {
      const box = detection?.bounding_box;
      return detection && typeof detection.class_name === 'string'
        && Number.isFinite(detection.confidence) && detection.confidence >= 0 && detection.confidence <= 1
        && box && ['x1', 'y1', 'x2', 'y2'].every((axis) => Number.isFinite(box[axis]))
        && box.x1 >= 0 && box.y1 >= 0 && box.x1 < box.x2 && box.y1 < box.y2
        && box.x2 <= item.imageWidth && box.y2 <= item.imageHeight;
    });
  }

  function safeServiceError(section, fallback) {
    const error = section?.error;
    return error && typeof error.message === 'string' ? error.message : fallback;
  }

  async function analyzeItem(item) {
    item.status = 'processing';
    item.error = '';
    renderItems();
    try {
      const formData = new FormData();
      formData.append('file', item.file, item.file.name);
      const response = await fetch(`${API_BASE_URL}${COMBINED_ANALYSIS_PATH}`, {
        method: 'POST',
        body: formData,
      });
      let payload = null;
      try { payload = await response.json(); } catch (_) { /* Use a safe status message below. */ }

      const yolo = payload?.yolo_detection;
      if (!['success', 'partial_success'].includes(payload?.workflow_status)) {
        item.status = 'failed';
        item.error = safeErrorMessage(response.status, payload);
        item.groqResult = null;
        item.groqError = 'Groq observations were unavailable.';
        return false;
      }
      if (yolo?.status !== 'success' || !validDetectionResult(yolo.result, item)) {
        item.status = 'failed';
        item.error = yolo?.status === 'success'
          ? 'YOLO returned detections that did not match this original image. Retry or remove this image.'
          : safeServiceError(yolo, safeErrorMessage(response.status, payload));
        item.groqResult = payload?.groq_analysis?.status === 'success' ? payload.groq_analysis.result : null;
        item.groqError = item.groqResult ? '' : safeServiceError(payload?.groq_analysis, 'Groq observations were unavailable.');
        return false;
      }

      item.yoloResult = yolo.result;
      item.groqResult = payload.groq_analysis?.status === 'success' ? payload.groq_analysis.result : null;
      item.groqError = item.groqResult ? '' : safeServiceError(payload.groq_analysis, 'Groq observations were unavailable. YOLO results are still usable.');
      item.status = 'success';
      item.error = '';
      return true;
    } catch (error) {
      item.status = 'failed';
      item.error = error instanceof TypeError
        ? 'Could not reach the SmartCargo AI backend. Check the service and retry this image.'
        : (error.message || 'This image could not be analyzed. Retry or remove it.');
      return false;
    } finally {
      renderItems();
    }
  }

  async function processItems(selectedItems = null) {
    if (isProcessing || !canEditFiles()) return;
    const work = (selectedItems || items).filter((item) => item.status === 'queued' || item.status === 'failed');
    if (!work.length) return;
    isProcessing = true;
    renderItems();
    setUploadStatus(`Analyzing ${work.length} image${work.length === 1 ? '' : 's'} independently with YOLO and Groq Vision…`);
    let failures = 0;
    try {
      for (const item of work) {
        // Each request carries exactly one original File. Sequential processing
        // avoids loading many high-resolution images into the service at once.
        if (items.includes(item)) {
          const succeeded = await analyzeItem(item);
          if (!succeeded) failures += 1;
        }
      }
    } finally {
      isProcessing = false;
      renderItems();
      const count = successfulItems().length;
      setUploadStatus(
        failures
          ? `${count} image${count === 1 ? '' : 's'} have usable YOLO results. ${failures} image${failures === 1 ? '' : 's'} failed and can be retried or removed.`
          : `${count} image${count === 1 ? '' : 's'} have successful YOLO results. Review the numbered carton overlays before continuing.`,
        failures ? 'error' : 'success',
      );
    }
  }

  function sameBox(first, second) {
    return first && second && ['x1', 'y1', 'x2', 'y2'].every((axis) => Number(first[axis]) === Number(second[axis]));
  }

  function mapInventoryImages(inventory) {
    const processed = successfulItems();
    if (!inventory || !UUID_PATTERN.test(inventory.inventory_id || '')
      || !Array.isArray(inventory.images) || inventory.images.length !== processed.length
      || !Array.isArray(inventory.cartons)) {
      throw new Error('The backend created a session but returned image or carton data that cannot be safely matched. Do not submit again.');
    }
    if (Number.isInteger(inventory.carton_count)
      && inventory.carton_count !== processed.reduce((sum, item) => sum + item.yoloResult.detections.length, 0)) {
      throw new Error('The backend carton count did not match the submitted YOLO results. Do not submit again.');
    }

    return processed.map((item, index) => {
      const image = inventory.images[index];
      const detection = item.yoloResult;
      if (!image || !UUID_PATTERN.test(image.image_id || '')
        || image.original_filename !== item.file.name
        || image.image_width !== detection.image_width
        || image.image_height !== detection.image_height
        || image.model_name !== detection.model_name) {
        throw new Error('Backend image records did not match the submitted image order and metadata. Do not submit again.');
      }
      const cartons = inventory.cartons.filter((carton) => carton?.source_image_id === image.image_id);
      if (cartons.length !== detection.detections.length) {
        throw new Error('Backend carton records could not be matched to their source image. Do not submit again.');
      }
      cartons.forEach((carton, cartonIndex) => {
        const source = detection.detections[cartonIndex];
        if (!UUID_PATTERN.test(carton.carton_id || '') || carton.source !== 'yolo'
          || !carton.original_detection
          || carton.original_detection.class_name !== source.class_name
          || Number(carton.original_detection.confidence) !== Number(source.confidence)
          || !sameBox(carton.original_detection.bounding_box, source.bounding_box)) {
          throw new Error('Backend carton IDs or detection order could not be safely matched. Do not submit again.');
        }
      });
      item.cartonRecords = cartons;
      return { item, image };
    });
  }

  function renderInventoryCreated(inventory) {
    const heading = createElement('h4', '', 'Inventory created');
    const sessionLine = createElement('p', '', `Session ID: ${inventory.inventory_id}`);
    const summary = createElement('p', '', `Images: ${inventory.images.length} · Cartons: ${inventory.carton_count}`);
    const mapping = createElement('ul', 'created-image-map');
    mappedImages.forEach(({ item, image }) => {
      const row = createElement('li', '', `${item.file.name} · Image ID ${image.image_id} · ${item.cartonRecords.length} cartons`);
      const cartonIds = createElement('ul', 'created-carton-ids');
      item.cartonRecords.forEach((carton, index) => {
        cartonIds.append(createElement('li', '', `Carton ${index + 1}: ${carton.carton_id}`));
      });
      row.append(cartonIds);
      mapping.append(row);
    });
    inventoryFeedback.replaceChildren(heading, sessionLine, summary, mapping);
    inventoryFeedback.hidden = false;
  }

  function navigateToInventory(inventoryId) {
    const destination = `inventory.html?inventory_id=${encodeURIComponent(inventoryId)}`;
    const link = createElement('a', 'btn btn-primary inventory-review-link', 'Open Carton Review');
    link.setAttribute('href', destination);
    inventoryFeedback.append(link);
    // Navigate only after every original File has been associated and stored.
    window.location.href = destination;
  }

  async function saveMappedImagesAndContinue() {
    if (isSavingImages || !createdInventory) return;
    isSavingImages = true;
    updateActions();
    const imageStore = window.SmartCargoImageStore;
    if (!imageStore || typeof imageStore.save !== 'function') {
      inventoryFeedback.dataset.state = 'warning';
      inventoryFeedback.append(createElement('p', 'inventory-image-warning', 'IndexedDB image storage is unavailable. The inventory exists, but the original images were not saved; do not resubmit the inventory.'));
      isSavingImages = false;
      updateActions();
      return;
    }

    const failures = [];
    for (const entry of mappedImages) {
      const imageId = entry.image.image_id;
      if (savedImageIds.has(imageId)) continue;
      try {
        await imageStore.save(createdInventory.inventory_id, imageId, entry.item.file);
        savedImageIds.add(imageId);
      } catch (_) {
        // A retry can safely recognize a prior completed add without guessing an ID.
        try {
          const existing = await imageStore.get(createdInventory.inventory_id, imageId);
          if (existing?.blob) {
            savedImageIds.add(imageId);
            continue;
          }
        } catch (_) { /* The original save error remains the user-facing state. */ }
        failures.push(entry.item.file.name);
      }
    }
    isSavingImages = false;
    renderInventoryCreated(createdInventory);
    if (failures.length) {
      inventoryFeedback.dataset.state = 'warning';
      inventoryFeedback.append(createElement(
        'p',
        'inventory-image-warning',
        `Some original images could not be stored: ${failures.join(', ')}. Successful saves are retained. Retry storage before opening the inventory.`,
      ));
      renderItems();
      updateActions();
      return;
    }
    inventoryFeedback.dataset.state = 'success';
    inventoryFeedback.append(createElement('p', 'inventory-image-saved', 'All original images were saved in this browser. Opening the inventory…'));
    renderItems();
    navigateToInventory(createdInventory.inventory_id);
  }

  async function createInventory() {
    if (createdInventory) {
      if (mappedImages.length) await saveMappedImagesAndContinue();
      return;
    }
    if (isCreatingInventory || isProcessing || creationStatusUnknown) return;
    const processed = successfulItems();
    if (!processed.length) {
      setUploadStatus('Analyze at least one image successfully before creating an inventory.', 'error');
      return;
    }
    isCreatingInventory = true;
    inventoryFeedback.hidden = true;
    inventoryFeedback.replaceChildren();
    updateActions();
    setUploadStatus(`Creating an inventory from ${processed.length} successful YOLO result${processed.length === 1 ? '' : 's'}…`);
    const body = {
      images: processed.map((item) => ({
        original_filename: item.file.name,
        source_detection: item.yoloResult,
      })),
    };
    try {
      const response = await fetch(`${API_BASE_URL}${BATCH_INVENTORY_PATH}`, {
        method: 'POST',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      let payload = null;
      try { payload = await response.json(); } catch (_) { /* Report a safe generic error below. */ }
      if (!response.ok) {
        inventoryFeedback.hidden = false;
        inventoryFeedback.dataset.state = 'error';
        inventoryFeedback.textContent = safeErrorMessage(response.status, payload);
        setUploadStatus('Inventory creation failed. Selected files and successful detection results are preserved; you can retry.', 'error');
        return;
      }

      // A successful response means the server may already have created the
      // session; lock submission before validating its mapping to prevent duplicates.
      createdInventory = payload;
      try {
        mappedImages = mapInventoryImages(payload);
      } catch (error) {
        creationStatusUnknown = true;
        inventoryFeedback.hidden = false;
        inventoryFeedback.dataset.state = 'warning';
        inventoryFeedback.textContent = error.message;
        return;
      }
      renderInventoryCreated(createdInventory);
      await saveMappedImagesAndContinue();
    } catch (error) {
      creationStatusUnknown = true;
      inventoryFeedback.hidden = false;
      inventoryFeedback.dataset.state = 'warning';
      inventoryFeedback.textContent = error instanceof TypeError
        ? 'Could not confirm the batch inventory request result. The server may have created it; do not submit again. Check the backend before retrying.'
        : 'The inventory request status is unknown. Do not submit again; check the backend first.';
    } finally {
      isCreatingInventory = false;
      updateActions();
    }
  }

  function selectFiles(fileList) {
    void addFiles(fileList);
    fileInput.value = '';
  }

  browseButton.addEventListener('click', () => {
    if (canEditFiles()) fileInput.click();
  });
  dropZone.addEventListener('click', (event) => {
    if (canEditFiles() && !event.target?.closest?.('button, a, input')) fileInput.click();
  });
  dropZone.addEventListener('keydown', (event) => {
    if (canEditFiles() && (event.key === 'Enter' || event.key === ' ')) {
      event.preventDefault();
      fileInput.click();
    }
  });
  fileInput.addEventListener('change', () => selectFiles(fileInput.files));
  analyzeButton.addEventListener('click', () => processItems());
  createInventoryButton.addEventListener('click', createInventory);

  ['dragenter', 'dragover'].forEach((eventName) => {
    dropZone.addEventListener(eventName, (event) => {
      event.preventDefault();
      event.stopPropagation();
      if (canEditFiles()) dropZone.classList.add('is-dragging');
    });
  });
  ['dragleave', 'dragend'].forEach((eventName) => {
    dropZone.addEventListener(eventName, (event) => {
      event.preventDefault();
      event.stopPropagation();
      if (eventName === 'dragend' || !dropZone.contains(event.relatedTarget)) dropZone.classList.remove('is-dragging');
    });
  });
  dropZone.addEventListener('drop', (event) => {
    event.preventDefault();
    event.stopPropagation();
    dropZone.classList.remove('is-dragging');
    if (canEditFiles()) selectFiles(event.dataTransfer?.files);
  });

  window.addEventListener('beforeunload', () => {
    items.forEach((item) => URL.revokeObjectURL(item.previewUrl));
  });

  renderItems();
})();
