<template>
  <el-card v-if="labels.length" class="portalProvider" shadow="never">
    <div class="heading">
      <strong>图创 AI</strong>
      <el-tag type="success" size="small">已接入 {{ labels.length }} 个模型</el-tag>
    </div>
    <p>使用团队接口，无需登录 Toonflow。费用由图创的模型供应商结算。</p>
    <div class="models">
      <el-tag v-for="label in labels" :key="label" type="info" effect="plain">{{ label }}</el-tag>
    </div>
  </el-card>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { readNodeModels } from "@toonflow/nodes-scaffold/nodeAi";

const props = defineProps<{ scope: "language" | "media" }>();
const labels = ref<string[]>([]);
onMounted(async () => {
  const models = await readNodeModels<{ providerId: string; label: string }>(props.scope).catch(() => []);
  labels.value = models.filter(model => model.providerId === "tuChuang").map(model => model.label);
});
</script>

<style lang="scss" scoped>
.portalProvider {
  margin-bottom: 12px;
  .heading, .models { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
  p { margin: 8px 0 12px; color: var(--el-text-color-secondary); font-size: 13px; line-height: 1.6; }
}
</style>
